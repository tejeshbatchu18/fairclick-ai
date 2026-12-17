"""Annotated, sanitized page preview: findings outlined with hover tooltips.

The scanned HTML is untrusted, so scripts, frames, event handlers, external
resources and javascript: links are removed before it is shown.
"""
from __future__ import annotations

import html as html_lib
import re
from typing import Any

from bs4 import BeautifulSoup, Comment

DROP_TAGS = ("script", "iframe", "frame", "frameset", "object", "embed", "applet", "base", "meta", "link",
             "noscript", "template", "portal")
CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:"
CSP_REMOTE = ("default-src 'none'; script-src 'none'; style-src 'unsafe-inline' https:; img-src data: https:; "
              "font-src data: https:")
"""With remote=True the site's own stylesheets, images and fonts may load over https. Scripts never run."""
"""Second line of defence: even if sanitizing missed something, no script runs and nothing external loads."""
STATUS_COLOR = {"verified": "#d9480f", "low_confidence": "#a0a0a0", "unexplained": "#1971c2"}
_URL_ATTRS = ("href", "src", "action", "formaction", "srcset", "poster", "data")


def _keep_remote(soup: BeautifulSoup, base_url: str) -> list:
    """Collect https stylesheets and images (resolved against base_url) to re-add after sanitizing."""
    from urllib.parse import urljoin
    keep = []
    for link in soup.find_all("link", href=True):
        rel = link.get("rel") or []
        rel = rel if isinstance(rel, list) else [rel]
        url = urljoin(base_url, str(link["href"]))
        if "stylesheet" in [r.lower() for r in rel] and url.startswith("https://"):
            keep.append(("css", None, url))
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src") or ""
        url = urljoin(base_url, str(src)) if src else ""
        if url.startswith("https://"):
            img["data-fc-src"] = url
    return keep


def sanitize(html: str, remote: bool = False, base_url: str = "") -> BeautifulSoup:
    """Parse and strip anything active. With remote=True, https stylesheets and images are kept."""
    soup = BeautifulSoup(html, "lxml")
    keep = _keep_remote(soup, base_url) if remote and base_url.startswith("https://") else []
    for t in soup.find_all(DROP_TAGS):
        t.decompose()
    for c in soup.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()
    for t in soup.find_all(True):
        for attr in list(t.attrs):
            low = attr.lower()
            val = str(t.attrs[attr])
            if low.startswith("on") or (low in _URL_ATTRS and not val.startswith("#")) or low == "style" and \
                    re.search(r"url\s*\(|expression\s*\(", val, re.I):
                del t.attrs[attr]
        if t.name == "form":
            t.attrs.pop("action", None)
    for st in soup.find_all("style"):
        st.string = re.sub(r"@import[^;]+;|url\s*\([^)]*\)", "", st.get_text())
    if keep or remote:
        for img in soup.find_all("img", attrs={"data-fc-src": True}):
            img["src"] = img["data-fc-src"]
        head = soup.head or soup.body or soup
        for kind, _, url in keep:
            link = soup.new_tag("link", rel="stylesheet", href=url)
            head.append(link)
    return soup


def annotate(html: str, findings: list[dict[str, Any]], remote: bool = False, base_url: str = "") -> str:
    """Sanitized HTML with each finding's element outlined, numbered and given a tooltip.

    remote=True (live pages only) also loads the site's own https stylesheets and images so the
    page looks like the real one; scripts are still removed and blocked by the CSP.
    """
    remote = remote and base_url.startswith("https://")
    soup = sanitize(html, remote, base_url)
    for n, f in enumerate(findings, start=1):
        try:
            el = soup.select_one(f["selector"])
        except Exception:  # noqa: BLE001 - selector from another parser
            el = None
        if el is None:
            continue
        color = STATUS_COLOR.get(f.get("status", ""), "#d9480f")
        el["data-fc"] = str(n)
        el["title"] = f"#{n} Possible {f.get('display_name', '')} - needs review"
        el["style"] = (el.get("style") or "") + f";outline:3px solid {color};outline-offset:2px;position:relative;"
    banner = soup.new_tag("div")
    banner["style"] = ("position:sticky;top:0;z-index:99999;background:#fff3bf;color:#222;font:13px sans-serif;"
                       "padding:6px 10px;border-bottom:1px solid #e0c200")
    banner.string = ("FairClick preview (scripts removed). Outlined = possible dark pattern, needs review. "
                     "Hover for details. Not legal advice.")
    css = soup.new_tag("style")
    css.string = ("html,body{background:#fff !important;color:#111}"
                  "[data-fc]::after{content:attr(data-fc);position:absolute;top:-10px;left:-10px;"
                  "background:#d9480f;color:#fff;font:bold 11px sans-serif;border-radius:9px;padding:1px 5px}")
    body = soup.body or soup
    body.insert(0, banner)
    if soup.head is None and soup.html is not None:
        soup.html.insert(0, soup.new_tag("head"))
    head = soup.head or body
    csp = soup.new_tag("meta")
    csp["http-equiv"] = "Content-Security-Policy"
    csp["content"] = CSP_REMOTE if remote else CSP
    head.insert(0, csp)
    head.append(css)
    return str(soup)


def dom_snippet(html: str, selector: str, limit: int = 1200) -> str:
    """Outer HTML of one element (sanitized, truncated) for the evidence viewer."""
    soup = sanitize(html)
    try:
        el = soup.select_one(selector)
    except Exception:  # noqa: BLE001
        el = None
    if el is None:
        return ""
    s = str(el)
    return s if len(s) <= limit else s[:limit] + "…"


def highlight(snippet: str, quote: str) -> str:
    """HTML-escaped snippet with the quote's text wrapped in <mark> where it appears."""
    esc = html_lib.escape(snippet)
    q = html_lib.escape(quote.strip())
    if q and q in esc:
        return esc.replace(q, f"<mark>{q}</mark>", 1)
    return esc
