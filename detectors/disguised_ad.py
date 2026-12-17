"""P2: links or slots that go to ad networks (or are marked as ads) with no visible ad label."""
from __future__ import annotations

import re

from detectors import register_detector
from detectors._common import cand
from scanner.models import Page

AD_HREF_RE = re.compile(
    r"doubleclick\.net|googlesyndication|googleadservices|adservice\.|/aclk\b|adclick|amazon-adsystem|"
    r"taboola|outbrain|criteo|adnxs|utm_medium=(?:cpc|ppc|paid|display|affiliate)",
    re.I,
)
AD_ATTR_RE = re.compile(r"(?:^|[\s_-])(?:ad|ads|advert|sponsored|promoted)(?:$|[\s_-])|ad-?slot|data-ad", re.I)
AD_LABEL_RE = re.compile(
    r"\b(?:ad|ads|advert(?:isement)?|sponsor(?:s|ed)?|promoted|paid (?:partnership|promotion)|supported by)\b", re.I)
CONTROL_LOOK_RE = re.compile(r"^\W*(?:download|start|play|continue|next|install|get (?:it|started))\b", re.I)


@register_detector("disguised_ad", severity=1)
def detect(page: Page):
    """Ad-network links, rel=sponsored links and ad-marked elements without 'Ad'/'Sponsored' nearby."""
    out = []
    for e in page.elements:
        if not e.visible or not e.text or not ({"link", "button"} & set(e.categories)):
            continue
        href = e.attrs.get("href", "")
        rel = e.attrs.get("rel", "")
        attr_blob = " ".join([e.attrs.get("class", ""), e.attrs.get("id", "")] +
                             [k for k in e.attrs if k.startswith("data-")])
        is_ad = bool(AD_HREF_RE.search(href) or "sponsored" in rel.lower() or AD_ATTR_RE.search(attr_blob))
        if not is_ad:
            continue
        labelled = AD_LABEL_RE.search(e.text) or AD_LABEL_RE.search(e.context) or \
            AD_LABEL_RE.search(e.attrs.get("aria-label", ""))
        if labelled:
            continue
        signal = "ad_styled_as_control" if CONTROL_LOOK_RE.search(e.text) else "unlabelled_ad"
        out.append(cand(e, signal, href=href[:200]))
    return out
