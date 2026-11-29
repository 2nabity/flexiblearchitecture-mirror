#!/usr/bin/env python3
"""Turn the wget mirror of the two WordPress sites into clean static sites.

Usage:  python3 build_static.py <mirror_dir> <output_dir>
Creates <output_dir>/flexiblearchitecture.eu and <output_dir>/laurapulgini.com
"""
import hashlib, os, re, shutil, sys
from urllib.parse import urlsplit, unquote, quote, parse_qsl
from bs4 import BeautifulSoup, Comment

SITES = ["flexiblearchitecture.eu", "laurapulgini.com"]
VENDOR_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor", "assets")
VENDOR_MAP = [  # external CDN file -> local copy inside each site
    (r"maxcdn\.bootstrapcdn\.com/bootstrap/4\.0\.0/css/bootstrap\.min\.css", "assets/vendor/bootstrap.min.css"),
    (r"maxcdn\.bootstrapcdn\.com/bootstrap/4\.0\.0/js/bootstrap\.min\.js", "assets/vendor/bootstrap.min.js"),
    (r"cdnjs\.cloudflare\.com/ajax/libs/popper\.js/1\.12\.3/umd/popper\.min\.js", "assets/vendor/popper.min.js"),
    (r"use\.fontawesome\.com/releases/v5\.0\.8/js/all\.js", "assets/vendor/fontawesome-all.js"),
    (r"fonts\.googleapis\.com/css\?family=Prompt", "assets/fonts/fonts-prompt.css"),
    (r"fonts\.googleapis\.com/css\?family=Roboto", "assets/fonts/fonts-roboto.css"),
]
CDN = ["i0.wp.com", "i1.wp.com", "i2.wp.com"]
VERSION_KEYS = {"ver", "v", "mk", "minify"}
DROP_QUERY_KEYS = {"is-pending-load", "ssl"}
EXCLUDE = re.compile(r"(^|/)(wp-json|feed|comments|embed)(/|$)|xmlrpc\.php|wlwmanifest\.xml|wp-login")
HTTPS_HOSTS = ("maxcdn.bootstrapcdn.com", "use.fontawesome.com", "cdnjs.cloudflare.com",
               "fonts.googleapis.com", "fonts.gstatic.com", "oss.maxcdn.com", "code.jquery.com")
URL_ATTRS = ["src", "href", "data-src", "poster", "data-lazy-src", "data-orig-file",
             "data-medium-file", "data-large-file", "data-bg"]
SRCSET_ATTRS = ["srcset", "data-lazy-srcset", "data-srcset"]
DROP_SCRIPT_SRC = ("stats.wp.com", "wp-embed", "jetpack-lazy-images", "intersection-observer",
                   "photon.min.js", "jetpack-carousel", "comment-reply", "wp-emoji", "devicepx",
                   "gravatar", "jetpack_vendor", "html5shiv", "respond.min.js")
DROP_INLINE_SCRIPT = ("_wpemojiSettings", "_stq", "jetpackCarouselStrings", "jetpackLazyImagesL10n",
                      "jetpack_remote_comment", "wpcom_reblog", "JetpackInstantSearchOptions")
DROP_LINK_REL = {"alternate", "edituri", "wlwmanifest", "https://api.w.org/", "shortlink", "pingback",
                 "dns-prefetch", "preconnect"}


def clean_name(rel):
    """'x.jpg?resize=800,534' -> 'x-resize-800-534.jpg'; version-only queries are dropped."""
    if "?" not in rel:
        return rel
    base, q = rel.split("?", 1)
    q = unquote(q)
    params = parse_qsl(q, keep_blank_values=True)
    params = [(k, v) for k, v in params if k not in DROP_QUERY_KEYS]
    if re.fullmatch(r"[\d.]+(\.\w+)?", q) or not params or all(k in VERSION_KEYS for k, _ in params):
        return base
    suffix = re.sub(r"[^a-z0-9]+", "-", "-".join(f"{k}-{v}" for k, v in params).lower()).strip("-")
    root, ext = os.path.splitext(base)
    return f"{root}-{suffix}{ext}"


def norm_query(q):
    params = [(k, v) for k, v in parse_qsl(unquote(q), keep_blank_values=True) if k not in DROP_QUERY_KEYS]
    return "&".join(f"{k}={v}" if v != "" else k for k, v in params)


def file_md5(p):
    return hashlib.md5(open(p, "rb").read()).hexdigest()


def build(mirror, out):
    # ---- 1. index every mirrored file and decide where it goes ----
    index = {}      # mirror key (relative path, literal '?') -> absolute source path
    outmap = {}     # mirror key -> output relative path ('site/...')
    taken = {}      # output path -> md5
    for root, dirs, files in os.walk(mirror):
        dirs[:] = [d for d in dirs if d != ".git"]
        for f in files:
            src = os.path.join(root, f)
            key = os.path.relpath(src, mirror).replace(os.sep, "/")
            index[key] = src
            parts = key.split("/")
            if parts[0] in SITES:
                site, rest = parts[0], "/".join(parts[1:])
            elif parts[0] in CDN and len(parts) > 1 and parts[1] in SITES:
                site, rest = parts[1], "/".join(parts[2:])
            else:
                continue
            if EXCLUDE.search(rest):
                continue
            target = f"{site}/{clean_name(rest)}"
            h = file_md5(src)
            if target in taken and taken[target] != h:
                # different content under the same clean name: keep it apart
                root_, ext = os.path.splitext(target)
                target = f"{root_}-{h[:6]}{ext}"
            taken[target] = h
            outmap[key] = target

    variants = {}   # 'site/path/img.jpg' (no query) -> [(size, output path)]
    for k, t in outmap.items():
        if re.search(r"\.(jpe?g|png|gif|webp)(\?|$)", k, re.I):
            p = k.split("/")
            if p[0] in CDN:
                p = p[1:]
            base = "/".join(p).split("?", 1)[0]
            variants.setdefault(base, []).append((os.path.getsize(index[k]), t))

    def fallback_image(url):
        s_ = urlsplit(url.strip())
        host = s_.netloc.lower().replace("www.", "")
        path = unquote(s_.path).lstrip("/")
        if host in CDN:
            base = path
        elif host in SITES:
            base = host + "/" + path
        else:
            return None
        v = variants.get(base)
        return max(v)[1] if v else None

    missing = set()

    def lookup(key):
        cands = [key]
        if "?" in key:
            b, q = key.split("?", 1)
            nq = norm_query(q)
            cands.append(f"{b}?{nq}" if nq else b)
        more = []
        for c in cands:
            p = c.split("/")
            if p[0] in CDN:
                more += ["/".join([h] + p[1:]) for h in CDN]
            c2 = c.rstrip("/")
            more += [c2 + "/index.html", c2 + ".html", c2 + "/"]
        for c in cands + more:
            if c in outmap:
                return c
        return None

    def resolve(url, here_key, site):
        """Return mirror key for url (or None if external / not found) plus fragment."""
        url = url.strip()
        if not url or url.startswith(("data:", "mailto:", "tel:", "#", "javascript:", "javascrip:")):
            return None, ""
        frag = ""
        if "#" in url:
            url, frag = url.split("#", 1)
            frag = "#" + frag
        s = urlsplit(url)
        if s.scheme in ("http", "https") or url.startswith("//"):
            host = s.netloc.lower()
            path = unquote(s.path) or "/"
            q = norm_query(s.query) if s.query else ""
            if host in (site, "www." + site) or host in SITES or host.replace("www.", "") in SITES:
                h = host.replace("www.", "")
                key = h + path
            elif host in CDN:
                key = host + path
            else:
                return None, frag
            if q:
                key += "?" + q
            if key.endswith("/"):
                key += "index.html"
            return lookup(key), frag
        if s.scheme:
            return None, frag
        rel = unquote(url)
        base = os.path.dirname(here_key)
        key = os.path.normpath(os.path.join(base, rel)).replace(os.sep, "/")
        if rel.endswith("/"):
            key += "/index.html"
        if key.startswith(".."):
            return None, frag
        return lookup(key), frag

    def rel_url(target, here_out):
        r = os.path.relpath(target, os.path.dirname(here_out)).replace(os.sep, "/")
        return quote(r, safe="/-_.~")

    def rewrite_one(url, here_key, here_out, site):
        k, frag = resolve(url, here_key, site)
        if k:
            return rel_url(outmap[k], here_out) + frag
        for pat, local in VENDOR_MAP:
            if re.search(pat, url):
                return rel_url(f"{site}/{local}", here_out)
        fb = fallback_image(url)
        if fb:
            return rel_url(fb, here_out) + frag
        s0 = urlsplit(url.strip())
        p0 = unquote(s0.path).lstrip("/")
        if s0.netloc.lower() in CDN and p0.startswith(site + "/wp-content/uploads/"):
            local = p0                      # point at the original file; reported as missing
            missing.add(local)
            return rel_url(local, here_out)
        s = urlsplit(url.strip())
        if s.scheme == "http" and s.netloc.lower() in HTTPS_HOSTS:
            return "https" + url.strip()[4:]
        return url

    def rewrite_srcset(val, here_key, here_out, site):
        items = []
        for part in re.split(r",\s+", val.strip()):
            bits = part.strip().split()
            if not bits:
                continue
            k, _ = resolve(bits[0], here_key, site)
            if not k:
                continue          # size never downloaded: leave it out of srcset
            bits[0] = rel_url(outmap[k], here_out)
            items.append(" ".join(bits))
        return ", ".join(items)

    def rewrite_css_text(css, here_key, here_out, site):
        def rep(m):
            q, u = m.group(1), m.group(2)
            if u.startswith("data:"):
                return m.group(0)
            return f"url({q}{rewrite_one(u, here_key, here_out, site)}{q})"
        css = re.sub(r"url\(\s*(['\"]?)([^)'\"]+)\1\s*\)", rep, css)
        css = re.sub(r"@import\s*(['\"])([^'\"]+)\1",
                     lambda m: f"@import {m.group(1)}{rewrite_one(m.group(2), here_key, here_out, site)}{m.group(1)}", css)
        return css

    def process_html(soup, key, target, site):
        for c in soup.find_all(string=lambda t: isinstance(t, Comment)):
            if "wp-" in c or "Jetpack" in c or "Site Kit" in c or "html5shiv" in c:
                c.extract()
        # scripts
        for sc in soup.find_all("script"):
            src = sc.get("src", "")
            txt = sc.string or ""
            if (src and any(d in src for d in DROP_SCRIPT_SRC)) or any(d in txt for d in DROP_INLINE_SCRIPT):
                sc.decompose()
                continue
            if txt and site in txt:
                sc.string = txt.replace(f"http:\\/\\/{site}", f"https:\\/\\/{site}").replace(f"http://{site}", f"https://{site}")
        for st in soup.find_all("style"):
            if st.string and "img.wp-smiley" in st.string:
                st.decompose()
            elif st.string:
                st.string = rewrite_css_text(st.string, key, target, site)
        for ln in soup.find_all("link"):
            rel = " ".join(ln.get("rel", [])).lower()
            if rel in DROP_LINK_REL or "oembed" in ln.get("href", "") or "wp-json" in ln.get("href", ""):
                ln.decompose()
        # Jetpack carousel / comments UI (needs WordPress to work)
        for sel in ["#jp-carousel-loading-overlay", ".jp-carousel-wrap", "#jp-carousel-comment-form",
                    ".jp-carousel-overlay", "#comments", ".comment-respond"]:
            for el in soup.select(sel):
                el.decompose()
        # Jetpack lazy images -> normal images
        for img in soup.find_all("img"):
            if img.get("data-lazy-src"):
                img["src"] = img["data-lazy-src"].replace("&is-pending-load=1", "").replace("?is-pending-load=1", "")
                if img.get("data-lazy-srcset"):
                    img["srcset"] = img["data-lazy-srcset"]
                elif img.get("srcset", "").startswith("data:"):
                    del img["srcset"]
                if img.get("data-lazy-sizes"):
                    img["sizes"] = img["data-lazy-sizes"]
                for a in ("data-lazy-src", "data-lazy-srcset", "data-lazy-sizes"):
                    if img.has_attr(a):
                        del img[a]
                img["class"] = [c for c in img.get("class", []) if c != "jetpack-lazy-image"]
                img["loading"] = "lazy"
            for a in list(img.attrs):
                if a in ("data-link", "data-permalink", "data-orig-file", "data-orig-size", "data-comments-opened",
                         "data-image-meta", "data-image-title", "data-image-description", "data-image-caption",
                         "data-medium-file", "data-large-file", "data-attachment-id", "data-recalc-dims",
                         "data-full-url", "data-lazy-fallback"):
                    del img[a]
        for ns in soup.find_all("noscript"):
            if ns.find("img", attrs={"data-lazy-fallback": True}) or "data-lazy-fallback" in str(ns):
                ns.decompose()
        # rewrite all URLs
        for tag in soup.find_all(True):
            for a in URL_ATTRS:
                if tag.has_attr(a) and isinstance(tag[a], str):
                    tag[a] = rewrite_one(tag[a], key, target, site)
            for a in SRCSET_ATTRS:
                if tag.has_attr(a):
                    new = rewrite_srcset(tag[a], key, target, site)
                    if new:
                        tag[a] = new
                    else:
                        del tag[a]
            if tag.has_attr("style") and "url(" in tag["style"]:
                tag["style"] = rewrite_css_text(tag["style"], key, target, site)
            if tag.name == "meta" and tag.has_attr("content") and re.match(r"https?://", tag["content"]) \
                    and re.search(r"\.(jpe?g|png|gif)", tag["content"], re.I):
                k_, _ = resolve(tag["content"], key, site)
                img_out = outmap.get(k_) if k_ else fallback_image(tag["content"])
                if img_out:
                    tag["content"] = f"https://{site}/" + quote(img_out.split("/", 1)[1], safe="/-_.~")
            if tag.name == "meta" and tag.has_attr("content") and f"http://{site}" in tag["content"]:
                tag["content"] = tag["content"].replace(f"http://{site}", f"https://{site}")
        for a in soup.find_all("a", href=True):
            if "wp-admin" in a["href"] or "wp-login" in a["href"]:
                a.unwrap()

    # ---- 2. write everything ----
    if os.path.exists(out):
        shutil.rmtree(out)
    stats = {s: {"html": 0, "css": 0, "other": 0} for s in SITES}
    for key, target in outmap.items():
        site = target.split("/")[0]
        dst = os.path.join(out, target)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        src = index[key]
        low = target.lower()
        if low.endswith(".html"):
            html = open(src, encoding="utf-8", errors="replace").read()
            soup = BeautifulSoup(html, "html.parser")
            process_html(soup, key, target, site)
            open(dst, "w", encoding="utf-8").write(str(soup))
            stats[site]["html"] += 1
        elif low.endswith(".css"):
            css = open(src, encoding="utf-8", errors="replace").read()
            open(dst, "w", encoding="utf-8").write(rewrite_css_text(css, key, target, site))
            stats[site]["css"] += 1
        else:
            shutil.copy2(src, dst)
            stats[site]["other"] += 1

    if missing:
        print("MISSING IMAGES (copy these from the Strato backup):")
        for m in sorted(missing):
            print("  ", m)
    for s in SITES:
        # GitHub Pages extras
        sd = os.path.join(out, s)
        if not os.path.isdir(sd):
            continue
        shutil.copytree(VENDOR_DIR, os.path.join(sd, "assets"), dirs_exist_ok=True)
        open(os.path.join(sd, ".nojekyll"), "w").write("")
        print(s, stats[s])


if __name__ == "__main__":
    build(sys.argv[1], sys.argv[2])
