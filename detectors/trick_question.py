"""P1: checkbox wording with double negatives or 'untick to opt out' phrasing."""
from __future__ import annotations

import re

from detectors import register_detector
from detectors._common import cand
from scanner.models import Page

NEGATION_RE = re.compile(
    r"\b(?:not|don'?t|do not|doesn'?t|no|never|without|opt[- ]?out|unsubscribe|uncheck|untick|decline|refuse|stop)\b",
    re.I,
)
OPTOUT_WORDING_RE = re.compile(
    r"\b(?:un-?check|un-?tick)\b|\bleave (?:this )?(?:box )?(?:un)?(?:checked|ticked)\b|"
    r"\b(?:tick|check|select|mark) (?:this |the )?(?:box )?if you (?:do not|don'?t|would not|wouldn'?t)\b",
    re.I,
)


def _max_negations_per_sentence(text: str) -> int:
    return max((len(NEGATION_RE.findall(s)) for s in re.split(r"[.!?;]", text)), default=0)


@register_detector("trick_question", severity=2)
def detect(page: Page):
    """Checkbox/radio labels with two or more negations in one sentence, or opt-out-by-ticking wording."""
    out = []
    for e in page.by_category("form_control"):
        if e.attrs.get("type", "").lower() not in ("checkbox", "radio") or not e.text:
            continue
        m = OPTOUT_WORDING_RE.search(e.text)
        negs = _max_negations_per_sentence(e.text)
        if negs >= 2:
            out.append(cand(e, "double_negative", negations=negs))
        elif m:
            out.append(cand(e, "opt_out_checkbox_wording", phrase=m.group(0)))
    return out
