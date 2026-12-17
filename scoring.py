"""Risk score, computed in code only (never by the LLM).

    raw   = sum(weight[pattern] * confidence) over VERIFIED findings
    score = round(100 * (1 - exp(-k * raw)))          k = 0.30 by default
    bands = 0-24 Low, 25-49 Moderate, 50-74 High, 75-100 Very high

All weights and constants live in config/weights.json. The same findings
always give the same score. When no LLM ran, a separate *provisional*
score is computed from rule findings at a fixed confidence and labelled
as unverified; it is never mixed into the main score.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

CONFIG_PATH = Path(__file__).resolve().parent / "config" / "weights.json"


@dataclass(frozen=True)
class ScoringConfig:
    weights: dict[str, float]
    k: float
    bands: tuple[tuple[int, int, str], ...]
    low_confidence_threshold: float
    provisional_confidence: float


def load_config(path: Path = CONFIG_PATH) -> ScoringConfig:
    """Read config/weights.json."""
    data = json.loads(path.read_text(encoding="utf-8"))
    weights = {k: float(v) for k, v in data["weights"].items()}
    if any(w <= 0 for w in weights.values()):
        raise ValueError("weights must be positive")
    bands = tuple((int(a), int(b), str(n)) for a, b, n in data["bands"])
    return ScoringConfig(weights, float(data["k"]), bands, float(data["low_confidence_threshold"]),
                         float(data["provisional_confidence"]))


@dataclass
class Contribution:
    candidate_id: str
    pattern: str
    weight: float
    confidence: float
    points: float


@dataclass
class ScoreResult:
    score: int
    band: str
    raw: float
    contributions: list[Contribution]
    weights: dict[str, float]
    k: float
    formula: str = "score = round(100 * (1 - exp(-k * raw))), raw = sum(weight * confidence)"
    provisional: bool = False
    note: str = ""
    counted: int = 0

    def to_dict(self) -> dict:
        return {"score": self.score, "band": self.band, "raw": self.raw, "k": self.k, "formula": self.formula,
                "weights": dict(self.weights), "provisional": self.provisional, "note": self.note,
                "counted": self.counted, "contributions": [c.__dict__ for c in self.contributions]}


def band_for(score: int, cfg: ScoringConfig) -> str:
    for lo, hi, name in cfg.bands:
        if lo <= score <= hi:
            return name
    raise ValueError(f"score {score} outside bands")


def compute_score(findings: Iterable, cfg: Optional[ScoringConfig] = None, provisional: bool = False) -> ScoreResult:
    """Score findings (objects or dicts with candidate_id, pattern, confidence)."""
    cfg = cfg or load_config()
    contribs: list[Contribution] = []
    for f in findings:
        get = f.get if isinstance(f, dict) else (lambda k, _f=f: getattr(_f, k))
        pattern = get("pattern")
        if pattern not in cfg.weights:
            raise ValueError(f"no weight configured for pattern {pattern!r}")
        conf = cfg.provisional_confidence if provisional else float(get("confidence"))
        if not 0 <= conf <= 1:
            raise ValueError("confidence must be in [0, 1]")
        w = cfg.weights[pattern]
        contribs.append(Contribution(get("candidate_id"), pattern, w, round(conf, 3), round(w * conf, 6)))
    contribs.sort(key=lambda c: (-c.points, c.pattern, c.candidate_id))
    raw = round(sum(c.points for c in contribs), 6)
    score = int(round(100 * (1 - math.exp(-cfg.k * raw))))
    note = ("Provisional: rule findings only, not checked by the LLM and verifier "
            f"(each counted at confidence {cfg.provisional_confidence})." if provisional else
            "Verified findings only. Low-confidence, unexplained and rejected findings are not counted.")
    return ScoreResult(score, band_for(score, cfg), raw, contribs, dict(cfg.weights), cfg.k,
                       provisional=provisional, note=note, counted=len(contribs))
