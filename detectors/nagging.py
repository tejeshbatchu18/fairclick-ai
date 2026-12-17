"""P2: stacked or repeated prompts interrupting the task (cookie banners excluded)."""
from __future__ import annotations

import re

from detectors import register_detector
from detectors._common import cand, norm, outermost
from scanner.models import Page

CONSENT_RE = re.compile(r"cookie|consent", re.I)
PROMPT_RE = re.compile(
    r"\bsubscribe\b|\bsign up\b|\bnewsletter\b|\bnotifications?\b|\b(?:install|download|get) (?:our |the )?app\b|"
    r"\bjoin\b|\bunlock\b|\b\d+% off\b|\bspin\b|\bremind me later\b|\bmaybe later\b|\brate us\b|\benable location\b",
    re.I,
)


@register_detector("nagging", severity=1)
def detect(page: Page):
    """Two or more non-consent prompts/popups on one page, or the same prompt text repeated."""
    prompts = [b for b in outermost(page.by_category("banner"))
               if b.text and not CONSENT_RE.search(b.text) and PROMPT_RE.search(b.text)]
    out, seen = [], {}
    for b in prompts:
        key = norm(b.text)
        if key in seen:
            out.append(cand(b, "repeated_prompt", first_seen=seen[key]))
        else:
            seen[key] = b.element_id
    if len(prompts) >= 2:
        flagged = {c.element_id for c in out}
        for b in prompts[1:]:
            if b.element_id not in flagged:
                out.append(cand(b, "multiple_prompts", prompt_count=len(prompts)))
    return out
