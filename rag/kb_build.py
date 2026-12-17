"""Build KB1, the static knowledge base: guideline, playbook and example chunks.

Guideline wording is never invented here. Sections are read from files in
kb/guidelines/. If there are none, one clearly marked placeholder chunk per
working label is created (source "PENDING - load official text") and the
status says so, so the UI can show a warning banner.

Each guideline section's heading is mapped to a FairClick working label:
first from kb/pattern_map.json (your confirmed mapping), else automatically
by matching the heading against a short list of common names for the
pattern. Run `python -m rag.kb_build` to review the mapping.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from detectors._labels import WORKING_LABELS
from scanner.models import Chunk, normalize_text

log = logging.getLogger(__name__)

KB_DIR = Path(__file__).resolve().parent.parent / "kb"
PENDING_SOURCE = "PENDING - load official text"
HEADER_RE = re.compile(r"^(SOURCE|REFERENCE|JURISDICTION|VERSION|PATTERN|LABEL|TITLE|SPLIT|SPLIT_AFTER)\s*:\s*(.*)$", re.I)
MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,3}\s+(.+?)\s*#*\s*$|^\s*={3,}\s*(.+?)\s*={3,}\s*$", re.M)
NUMBERED_RE = re.compile(r"^\s*\(?(\d{1,2})[.)]\s+([A-Z][^\n]{1,90}?)(?:\s*[.:–—-]+\s|\s*$)", re.M)
MIN_NUMBERED = 3

# Common names used to suggest a mapping from an official heading to a working label.
# These are matching hints only; they never become guideline text.
ALIASES: dict[str, list[str]] = {
    "preselected_addon": ["pre-selected", "preselected", "pre selected", "default option", "pre-ticked", "pre-checked"],
    "false_urgency": ["false urgency", "urgency"],
    "drip_pricing": ["drip pricing", "drip", "hidden cost", "hidden charges", "hidden fee"],
    "confirmshaming": ["confirm shaming", "confirmshaming", "confirm-shaming", "shaming"],
    "basket_sneaking": ["basket sneaking", "sneak into basket", "sneaking", "cart sneaking"],
    "subscription_trap": ["subscription trap", "subscription", "roach motel", "hard to cancel"],
    "fake_scarcity": ["scarcity", "social proof", "low stock"],
    "consent_asymmetry": ["consent", "cookie", "privacy zuckering"],
    "hidden_optout": ["hidden opt-out", "visual interference", "obstruction", "hidden information"],
    "trick_question": ["trick question", "trick wording", "double negative"],
    "forced_account": ["forced action", "forced account", "forced registration", "forced continuity", "data collection"],
    "bait_and_switch": ["bait and switch", "bait & switch", "bait-and-switch"],
    "nagging": ["nagging", "nag"],
    "disguised_ad": ["disguised advertisement", "disguised ad", "disguised ads", "native ad"],
    "countdown_reset": ["countdown reset", "fake countdown", "fake timer"],
}


@dataclass
class GuidelineSection:
    """One section of official text before it becomes a chunk."""

    heading: str
    text: str
    file: str
    source: str
    reference: str
    jurisdiction: Optional[str]
    version: str
    label_hint: Optional[str] = None
    """From a LABEL: header (a FairClick working label)."""


@dataclass
class KBStatus:
    """What was loaded. `pending` drives the UI warning banner."""

    pending: bool
    message: str
    guideline_files: list[str] = field(default_factory=list)
    sections: int = 0
    mapping: dict[str, str] = field(default_factory=dict)
    """working label -> official heading"""
    mapping_source: dict[str, str] = field(default_factory=dict)
    """working label -> 'pattern_map.json' | 'auto' | 'PATTERN header'"""
    unmapped_labels: list[str] = field(default_factory=list)
    unmatched_sections: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class KnowledgeBase:
    """KB1 chunks plus load status."""

    guidelines: list[Chunk]
    playbook: list[Chunk]
    examples: list[Chunk]
    status: KBStatus

    def all(self) -> list[Chunk]:
        return self.guidelines + self.playbook + self.examples

    def by_id(self, chunk_id: str) -> Optional[Chunk]:
        return next((c for c in self.all() if c.id == chunk_id), None)

    def playbook_for(self, label: str) -> Optional[Chunk]:
        return next((c for c in self.playbook if c.pattern == label), None)

    def labels(self) -> list[str]:
        """Defined pattern labels (working labels) for the classifier."""
        return list(WORKING_LABELS)

    def display_name(self, label: str) -> str:
        """Official name when mapped (with the FairClick title if the section is shared), else the working title."""
        title = WORKING_LABELS.get(label, {}).get("title", label)
        official = self.status.mapping.get(label)
        if not official:
            return title
        shared = sum(1 for h in self.status.mapping.values() if h == official) > 1
        return f"{official} ({title.lower()})" if shared and official.lower() != title.lower() else official


# ------------------------------------------------------------------ parsing
def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "x"


def split_header(text: str) -> tuple[dict[str, str], str]:
    """Read KEY: value lines at the top of a file. Returns (header, body)."""
    header: dict[str, str] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line and header:
            i += 1
            break
        m = HEADER_RE.match(line)
        if not m:
            break
        header[m.group(1).upper()] = m.group(2).strip()
        i += 1
    return header, "\n".join(lines[i:]).strip()


def _clean_heading(h: str) -> str:
    return re.sub(r"[\s.:–—-]+$", "", normalize_text(h))


def split_sections(body: str, header: dict[str, str]) -> list[tuple[str, str]]:
    """(heading, text) pairs. Text keeps the heading line; nothing is reworded."""
    if header.get("PATTERN"):
        return [(header["PATTERN"], body)]
    preamble: list[tuple[str, str]] = []
    marker = header.get("SPLIT_AFTER")
    if marker:
        pos = body.lower().find(marker.lower())
        if pos >= 0:
            if body[:pos].strip():
                preamble = [("Preamble", body[:pos].strip())]
            body = body[pos:]
    heads = [(m.start(), _clean_heading(m.group(1) or m.group(2))) for m in MD_HEADING_RE.finditer(body)]
    numbered = header.get("SPLIT", "").lower() == "numbered"
    if not heads and (numbered or len(NUMBERED_RE.findall(body)) >= MIN_NUMBERED):
        heads = [(m.start(), _clean_heading(m.group(2))) for m in NUMBERED_RE.finditer(body)]
    if not heads:
        title = header.get("TITLE") or ""
        return preamble + [(title or "Untitled section", body)]
    out = list(preamble)
    if heads[0][0] > 0 and body[:heads[0][0]].strip():
        out.append(("Introduction", body[:heads[0][0]].strip()))
    for (start, head), nxt in zip(heads, heads[1:] + [(len(body), "")]):
        text = body[start:nxt[0]].strip()
        if text:
            out.append((head, text))
    return out


def _read_pdf(path: Path, warnings: list[str]) -> Optional[str]:
    try:
        from pypdf import PdfReader
    except ImportError:
        warnings.append(f"{path.name}: install pypdf to read PDF files.")
        return None
    try:
        return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
    except Exception as exc:  # noqa: BLE001 - malformed PDFs
        warnings.append(f"{path.name}: could not read PDF ({type(exc).__name__}).")
        return None


def load_guideline_sections(folder: Path, warnings: list[str]) -> tuple[list[GuidelineSection], list[str]]:
    """Read every guideline file. Returns sections and the file names used."""
    sections: list[GuidelineSection] = []
    used: list[str] = []
    if not folder.is_dir():
        return sections, used
    for path in sorted(folder.iterdir()):
        name = path.name
        if name.lower().startswith("readme") or name.startswith(".") or name.endswith(".meta.txt"):
            continue
        if path.suffix.lower() == ".pdf":
            raw = _read_pdf(path, warnings)
            meta = path.with_name(path.stem + ".meta.txt")
            head_text = meta.read_text(encoding="utf-8") if meta.exists() else ""
            header, _ = split_header(head_text)
        elif path.suffix.lower() in (".txt", ".md"):
            raw = path.read_text(encoding="utf-8", errors="replace")
            header, raw = split_header(raw)
        else:
            continue
        if not raw or not raw.strip():
            warnings.append(f"{name}: no text found.")
            continue
        if not header.get("SOURCE"):
            warnings.append(f"{name}: no SOURCE line; the file name is used as the source.")
        version = header.get("VERSION") or hashlib.sha1(raw.encode()).hexdigest()[:8]
        used.append(name)
        for heading, text in split_sections(raw.strip(), header):
            sections.append(GuidelineSection(
                heading=heading, text=text, file=name,
                source=header.get("SOURCE") or name,
                reference=" | ".join(x for x in (header.get("REFERENCE"), heading) if x),
                jurisdiction=header.get("JURISDICTION") or None,
                version=version,
                label_hint=header.get("LABEL") or None,
            ))
    return sections, used


# ------------------------------------------------------------------ mapping
def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9& ]+", " ", s.lower()).strip()


def suggest_label(heading: str) -> Optional[str]:
    """Working label whose alias appears in the heading (longest alias wins)."""
    h = f" {_norm(heading)} "
    best: tuple[int, Optional[str]] = (0, None)
    for label, aliases in ALIASES.items():
        for a in aliases:
            a_n = _norm(a)
            if a_n and f" {a_n} " in h and len(a_n) > best[0]:
                best = (len(a_n), label)
    return best[1]


def map_sections(sections: list[GuidelineSection], overrides: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """Map working labels to official headings. Overrides win; each heading maps to one label."""
    headings = [s.heading for s in sections]
    mapping: dict[str, str] = {}
    source: dict[str, str] = {}
    for label, heading in overrides.items():  # confirmed by the user
        if label in WORKING_LABELS and heading in headings:
            mapping[label] = heading
            source[label] = "pattern_map.json"
    taken = set(mapping.values())
    for s in sections:
        if s.label_hint in WORKING_LABELS and s.label_hint not in mapping and s.heading not in taken:
            mapping[s.label_hint] = s.heading
            source[s.label_hint] = "LABEL header"
            taken.add(s.heading)
    for s in sections:
        if s.heading in taken:
            continue
        label = suggest_label(s.heading)
        if label and label not in mapping:
            mapping[label] = s.heading
            source[label] = "auto"
            taken.add(s.heading)
    return mapping, source


# ------------------------------------------------------------------ chunks
def _placeholder(label: str) -> Chunk:
    info = WORKING_LABELS[label]
    return Chunk(
        id=f"guideline:pending:{label}",
        kind="guideline",
        pattern=label,
        text=f"{PENDING_SOURCE}. Placeholder for '{info['title']}'. No official wording is loaded for this "
             f"pattern yet. FairClick working description (not official): {info['what']}",
        source=PENDING_SOURCE,
        reference=PENDING_SOURCE,
        jurisdiction=None,
        version="pending",
        meta={"placeholder": True},
    )


def _load_playbook(folder: Path) -> list[Chunk]:
    out = []
    for path in sorted(folder.glob("*.md")):
        header, body = split_header(path.read_text(encoding="utf-8"))
        label = header.get("PATTERN") or path.stem
        out.append(Chunk(id=f"playbook:{label}", kind="playbook", pattern=label, text=body,
                         source=header.get("SOURCE", "FairClick detection playbook"),
                         reference=f"kb/playbook/{path.name}", version="1"))
    return out


def _load_examples(folder: Path) -> list[Chunk]:
    out = []
    for path in sorted(folder.glob("*.json")):
        for row in json.loads(path.read_text(encoding="utf-8")):
            out.append(Chunk(
                id=f"example:{row['id']}", kind="example", pattern=row["pattern"],
                text=f"{row['text']} | context: {row.get('context', '')} | signal: {row.get('signal', '')}",
                source=row.get("note", "labelled example"), reference=f"kb/examples/{path.name}#{row['id']}",
                version="1", meta={"example_text": row["text"], "signal": row.get("signal", "")},
            ))
    return out


def build_kb(kb_dir: Path = KB_DIR) -> KnowledgeBase:
    """Load guidelines (or placeholders), playbook and examples."""
    warnings: list[str] = []
    sections, files = load_guideline_sections(kb_dir / "guidelines", warnings)
    overrides: dict[str, str] = {}
    map_file = kb_dir / "pattern_map.json"
    if map_file.exists():
        try:
            overrides = {k: v for k, v in json.loads(map_file.read_text(encoding="utf-8")).items() if v}
        except ValueError:
            warnings.append("kb/pattern_map.json is not valid JSON; ignored.")
    mapping, source = map_sections(sections, overrides)
    labels_by_heading: dict[str, list[str]] = {}
    for label, h in mapping.items():  # several FairClick labels may share one official section
        labels_by_heading.setdefault(h, []).append(label)

    guidelines: list[Chunk] = []
    for n, s in enumerate(sections, start=1):
        labels = labels_by_heading.get(s.heading, [])
        guidelines.append(Chunk(
            id=f"guideline:{slug(Path(s.file).stem)}:{n}:{slug(s.heading)}",
            kind="guideline", pattern=labels[0] if labels else None, text=s.text, source=s.source,
            reference=s.reference, jurisdiction=s.jurisdiction, version=s.version,
            meta={"official_name": s.heading, "file": s.file, "placeholder": False, "labels": labels},
        ))
    unmapped = [label for label in WORKING_LABELS if label not in mapping]
    guidelines.extend(_placeholder(label) for label in unmapped)

    pending = not sections
    if pending:
        message = ("Official guideline text is not loaded. Findings cite placeholder text marked "
                   f"'{PENDING_SOURCE}'. Add the official text to kb/guidelines/.")
    elif unmapped:
        message = (f"Guideline text loaded ({len(sections)} sections). {len(unmapped)} FairClick patterns have no "
                   "matching official section and use placeholders.")
    else:
        message = f"Guideline text loaded ({len(sections)} sections); every pattern is mapped."
    status = KBStatus(
        pending=pending, message=message, guideline_files=files, sections=len(sections),
        mapping=mapping, mapping_source=source, unmapped_labels=unmapped,
        unmatched_sections=[s.heading for s in sections if s.heading not in labels_by_heading],
        warnings=warnings,
    )
    return KnowledgeBase(guidelines, _load_playbook(kb_dir / "playbook"), _load_examples(kb_dir / "examples"), status)


def main(argv: Optional[list[str]] = None) -> int:
    """Print what was loaded and the label mapping; write a suggestion file."""
    kb = build_kb()
    st = kb.status
    print(("WARNING: " if st.pending or st.unmapped_labels else "") + st.message)
    print(f"guideline files: {st.guideline_files or 'none'}  sections: {st.sections}")
    print(f"chunks: {len(kb.guidelines)} guideline, {len(kb.playbook)} playbook, {len(kb.examples)} examples")
    if st.sections:
        print("\nmapping (working label -> official heading):")
        for label in WORKING_LABELS:
            h = st.mapping.get(label)
            print(f"  {label:<20} -> {h!r} ({st.mapping_source[label]})" if h else f"  {label:<20} -> (none, placeholder)")
        for h in st.unmatched_sections:
            print(f"  unmatched official section: {h!r}")
        out = KB_DIR / "pattern_map.suggested.json"
        out.write_text(json.dumps({k: st.mapping.get(k, "") for k in WORKING_LABELS}, indent=2, ensure_ascii=False),
                       encoding="utf-8")
        print(f"\nReview {out.name}, correct it, and save it as kb/pattern_map.json to confirm the mapping.")
    for w in st.warnings:
        print(f"warning: {w}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
