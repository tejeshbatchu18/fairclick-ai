"""Verifier: every LLM finding must pass V1-V6 or it is rejected (and logged).

V1  every cited guideline chunk id was retrieved for that candidate (and at
    least one cited chunk is for the finding's pattern or unmapped);
V2  page_quote appears verbatim in the page's DOM text;
V3  pattern is a defined label ("none" = dismissed, not a finding);
V4  the explanation has no amount, date or name absent from the cited text;
V5  wording says "possible" and "needs review" and none of illegal / violates /
    unlawful (rewritten with a template where possible, else rejected);
V6  confidence below the threshold -> low-confidence list, excluded from the score.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from detectors._common import DATE_RE
from detectors._labels import WORKING_LABELS
from detectors._registry import Candidate
from rag.kb_build import KnowledgeBase
from rag.retriever import RetrievalBundle, covers
from scanner.models import Page, normalize_text

LOW_CONFIDENCE_THRESHOLD = 0.5
BANNED_RE = re.compile(r"\b(?:illegal\w*|unlawful\w*|violat\w*)\b", re.I)
REQUIRED_PHRASES = ("possible", "needs review")
NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
MONTH_RE = re.compile(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b", re.I)
NAME_RE = re.compile(r"\b[A-Z][A-Za-z0-9]{2,}\b")
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
MAX_SENTENCES = 2
DEFAULT_ADVICE = "Look at this part of the page carefully before you continue."
NOT_LEGAL_ADVICE = "Not legal advice."
_ALWAYS_OK_NAMES = {"FairClick", "The", "This", "These", "That", "Possible", "Needs", "Review"}


@dataclass
class Finding:
    """A possible dark pattern for human review. Never a legal verdict."""

    candidate_id: str
    detector: str
    signal: str
    page_id: str
    element_id: str
    selector: str
    pattern: str
    display_name: str
    confidence: Optional[float]
    explanation: str
    guideline_chunk_ids: list[str]
    page_quote: str
    user_advice: str
    status: str
    """verified | low_confidence | unexplained"""
    guideline_pending: bool = False
    rewritten: list[str] = field(default_factory=list)
    tag: str = "possible, needs review"
    language: str = "en"
    explanation_local: str = ""
    """Machine translation of the verified English text (hi/te); empty if it failed the checks."""
    user_advice_local: str = ""

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class Rejection:
    """A finding the verifier refused, with the rule and reason."""

    candidate_id: str
    rule: str
    reason: str
    raw: dict

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _numbers(text: str) -> set[str]:
    out = set()
    for n in NUMBER_RE.findall(text):
        v = n.replace(",", "").rstrip(".")
        out.add(v)
        if "." in v:
            out.add(v.rstrip("0").rstrip("."))
    return out


def _sentences(text: str) -> list[str]:
    return [s for s in SENTENCE_RE.split(normalize_text(text)) if s]


class Verifier:
    """Checks raw LLM findings against what was actually retrieved and what is on the page."""

    def __init__(self, kb: KnowledgeBase, threshold: float = LOW_CONFIDENCE_THRESHOLD) -> None:
        self.kb = kb
        self.threshold = threshold
        self.labels = set(kb.labels())
        allowed = set(_ALWAYS_OK_NAMES)
        for label in self.labels:
            allowed.update(NAME_RE.findall(kb.display_name(label)))
            allowed.update(NAME_RE.findall(WORKING_LABELS[label]["title"]))
        self._allowed_names = allowed

    # -------------------------------------------------------------- entry point
    def check(self, raw: Any, c: Candidate, b: RetrievalBundle, page: Page,
              language: str = "en") -> Finding | Rejection | None:
        """Finding (verified or low confidence), Rejection, or None when the model answered 'none'."""
        if not isinstance(raw, dict):
            return Rejection(c.candidate_id, "SCHEMA", "finding is not an object", {"value": repr(raw)[:200]})
        problem = self._schema(raw)
        if problem:
            return Rejection(c.candidate_id, "SCHEMA", problem, raw)
        pattern = raw["pattern"].strip()
        if pattern.lower() == "none":
            return None
        if pattern not in self.labels:                                        # V3
            return Rejection(c.candidate_id, "V3", f"pattern {pattern!r} is not a defined label", raw)

        cited = [str(x) for x in raw["guideline_chunk_ids"]]
        retrieved = {h.chunk.id: h.chunk for h in b.guidelines}
        if not cited:                                                          # V1
            return Rejection(c.candidate_id, "V1", "no guideline chunk cited", raw)
        unknown = [x for x in cited if x not in retrieved]
        if unknown:
            return Rejection(c.candidate_id, "V1", f"cited chunk(s) not retrieved for this candidate: {unknown}", raw)
        chunks = [retrieved[x] for x in cited]
        if not any(ch.pattern is None or covers(ch, pattern) for ch in chunks):
            return Rejection(c.candidate_id, "V1", "cited guideline chunks are about a different pattern", raw)

        quote = normalize_text(raw["page_quote"])                              # V2
        if len(quote) < 3 or not page.contains_text(quote):
            return Rejection(c.candidate_id, "V2", "page_quote does not appear verbatim on the page", raw)

        cited_text = " ".join([ch.text for ch in chunks] + [quote, c.text])
        missing = self._unsupported_facts(raw["explanation"], cited_text)      # V4
        if missing:
            return Rejection(c.candidate_id, "V4", f"explanation mentions facts not in the cited text: {missing}", raw)

        name = self.kb.display_name(pattern)                                  # V5
        explanation, advice, rewrites = self._fix_wording(raw["explanation"], raw["user_advice"], name, quote)
        if explanation is None:
            return Rejection(c.candidate_id, "V5", "wording could not be made safe with the template", raw)

        conf = float(raw["confidence"])                                        # V6
        status = "verified" if conf >= self.threshold else "low_confidence"
        local_expl, local_adv = self._local_text(raw, explanation, advice, cited_text, language)
        return Finding(
            candidate_id=c.candidate_id, detector=c.detector, signal=c.signal, page_id=c.page_id,
            element_id=c.element_id, selector=c.selector, pattern=pattern, display_name=name,
            confidence=round(conf, 3), explanation=explanation, guideline_chunk_ids=cited, page_quote=quote,
            user_advice=advice, status=status,
            guideline_pending=any(ch.meta.get("placeholder") for ch in chunks), rewritten=rewrites,
            language=language, explanation_local=local_expl, user_advice_local=local_adv,
        )

    @staticmethod
    def _local_text(raw: dict, explanation: str, advice: str, cited_text: str, language: str) -> tuple[str, str]:
        """Keep a translation only if it adds no numbers and no legal-verdict words (else drop it)."""
        if language == "en":
            return "", ""
        allowed = _numbers(explanation + " " + advice + " " + cited_text)
        out = []
        for key in ("explanation_local", "user_advice_local"):
            text = raw.get(key)
            if not isinstance(text, str) or not text.strip() or BANNED_RE.search(text):
                return "", ""
            if not _numbers(text) <= allowed:
                return "", ""
            out.append(normalize_text(text))
        return out[0], out[1]

    # -------------------------------------------------------------- rules
    @staticmethod
    def _schema(raw: dict) -> Optional[str]:
        for key, typ in (("pattern", str), ("explanation", str), ("page_quote", str), ("user_advice", str),
                         ("guideline_chunk_ids", list)):
            if not isinstance(raw.get(key), typ):
                return f"field {key!r} missing or wrong type"
        conf = raw.get("confidence")
        if isinstance(conf, bool) or not isinstance(conf, (int, float)) or not 0 <= conf <= 1:
            return "confidence must be a number from 0 to 1"
        return None

    def _unsupported_facts(self, explanation: str, cited_text: str) -> list[str]:
        """V4: amounts/numbers, dates (month words) and names in the explanation but not in the cited text."""
        missing: list[str] = []
        have_nums = _numbers(cited_text)
        missing += [n for n in sorted(_numbers(explanation)) if n not in have_nums]
        lower = cited_text.lower()
        for m in DATE_RE.finditer(explanation):
            for month in MONTH_RE.findall(m.group(0)):
                if month.lower() not in lower:
                    missing.append(m.group(0))
        for sent in _sentences(explanation):
            words = NAME_RE.findall(sent)
            first = sent.split()[0].strip("\"'(“”‘’.,:;!?") if sent.split() else ""
            for w in words:
                if w == first or w in self._allowed_names:
                    continue
                if w.lower() not in lower:
                    missing.append(w)
        return list(dict.fromkeys(missing))

    @staticmethod
    def _fix_wording(explanation: str, advice: str, name: str, quote: str) -> tuple[Optional[str], str, list[str]]:
        """V5: drop sentences with banned words, add 'possible ... needs review' via template."""
        rewrites: list[str] = []
        sents = _sentences(explanation)
        kept = [s for s in sents if not BANNED_RE.search(s)]
        if len(kept) != len(sents):
            rewrites.append("removed legal-verdict wording")
        if len(kept) > MAX_SENTENCES:
            kept = kept[:MAX_SENTENCES]
            rewrites.append(f"trimmed to {MAX_SENTENCES} sentences")
        text = " ".join(kept)
        if not text:
            text = f'This is a possible {name.lower()} and needs review: the page shows "{quote}".'
            rewrites.append("explanation replaced by template")
        low = text.lower()
        if not all(p in low for p in REQUIRED_PHRASES):
            text = f"Possible {name.lower()}, needs review: {text}"
            rewrites.append("added 'possible, needs review'")

        adv_sents = [s for s in _sentences(advice) if not BANNED_RE.search(s)]
        new_advice = " ".join(adv_sents[:1]) or DEFAULT_ADVICE
        if new_advice != normalize_text(advice):
            rewrites.append("user advice adjusted")

        final = text.lower()
        if BANNED_RE.search(text) or BANNED_RE.search(new_advice) or not all(p in final for p in REQUIRED_PHRASES):
            return None, new_advice, rewrites
        return text, new_advice, rewrites


def unexplained_finding(c: Candidate, b: Optional[RetrievalBundle], kb: KnowledgeBase, page: Page) -> Finding:
    """Rule-only finding when the LLM is unavailable or skipped the candidate."""
    pattern = c.detector if c.detector in kb.labels() else "none"
    name = kb.display_name(pattern)
    guides = [h.chunk for h in (b.guidelines if b else []) if covers(h.chunk, pattern)][:1]
    quote = normalize_text(c.text) if page.contains_text(c.text) else ""
    return Finding(
        candidate_id=c.candidate_id, detector=c.detector, signal=c.signal, page_id=c.page_id,
        element_id=c.element_id, selector=c.selector, pattern=pattern, display_name=name, confidence=None,
        explanation=(f"Possible {name.lower()}, needs review: FairClick's rules flagged this element "
                     f"({c.signal.replace('_', ' ')}). No AI explanation is available."),
        guideline_chunk_ids=[g.id for g in guides], page_quote=quote, user_advice=DEFAULT_ADVICE,
        status="unexplained", guideline_pending=any(g.meta.get("placeholder") for g in guides),
    )
