# Static rebuild tools

Turns the wget mirror (flexiblearchitecture.eu + laurapulgini.com) into two clean static sites
with no WordPress: all pages, text and images local, CDN libraries and Google Fonts hosted locally.

    python3 -m pip install beautifulsoup4
    python3 tools/build_static.py . ../static-sites

Output: ../static-sites/flexiblearchitecture.eu and ../static-sites/laurapulgini.com
Each folder is the full contents of one GitHub Pages repository.
