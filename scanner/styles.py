"""A small CSS cascade resolver.

Resolves only what FairClick needs: color, background colour, font size,
display, visibility and opacity. Sources are <style> blocks, extra CSS
(uploaded .css files or fetched stylesheets) and inline style attributes.

Limits (by design): no layout, no pseudo-classes (:hover etc.), no
pseudo-elements, no media-query evaluation (print rules are skipped,
others are applied), no CSS variables, no off-screen positioning checks.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

import soupsieve
import tinycss2
import tinycss2.color3
from bs4 import BeautifulSoup, Tag

from scanner.models import RGBA, Style

log = logging.getLogger(__name__)

ROOT_FONT_PX = 16.0
WHITE: RGBA = (1.0, 1.0, 1.0, 1.0)
BLACK: RGBA = (0.0, 0.0, 0.0, 1.0)
MAX_RULES = 20000
"""Hard cap on CSS rules so a huge stylesheet cannot stall a scan."""
MAX_MATCH_CHECKS = 3_000_000
"""Cap on selector-vs-element checks; past it remaining rules are skipped (with a warning)."""

TRACKED = {"color", "background-color", "background", "font-size", "display", "visibility", "opacity"}

# Default font-size scale for tags, relative to the parent (em).
TAG_FONT_EM = {
    "h1": 2.0, "h2": 1.5, "h3": 1.17, "h4": 1.0, "h5": 0.83, "h6": 0.67,
    "small": 0.833, "sub": 0.83, "sup": 0.83,
}
FONT_KEYWORDS_PX = {
    "xx-small": 9.0, "x-small": 10.0, "small": 13.0, "medium": 16.0,
    "large": 18.0, "x-large": 24.0, "xx-large": 32.0, "xxx-large": 48.0,
}
HIDDEN_TAGS = {"script", "style", "noscript", "template", "head", "title", "meta", "link"}

_UNSUPPORTED_SELECTOR_RE = re.compile(
    r"::|:(hover|focus|focus-within|focus-visible|active|visited|link|before|after|"
    r"first-line|first-letter|placeholder|selection|target)\b",
    re.I,
)
_LENGTH_RE = re.compile(r"^(-?\d*\.?\d+)(px|pt|em|rem|%|vw|vh)?$", re.I)


@dataclass(frozen=True)
class _Decl:
    important: bool
    specificity: tuple[int, int, int, int]
    order: int
    name: str
    value: str


def specificity(selector: str) -> tuple[int, int, int, int]:
    """Approximate CSS specificity as (inline, ids, classes/attrs/pseudo, tags)."""
    s = re.sub(r"\"[^\"]*\"|'[^']*'", "", selector)
    s = re.sub(r":(not|is|where|has)\(", " ", s)
    ids = len(re.findall(r"#[\w-]+", s))
    classes = len(re.findall(r"\.[\w-]+", s)) + len(re.findall(r"\[[^\]]*\]", s))
    classes += len(re.findall(r"(?<!:):[\w-]+", s))
    s_no = re.sub(r"#[\w-]+|\.[\w-]+|\[[^\]]*\]|:[\w-]+", " ", s)
    tags = len([t for t in re.findall(r"(?:^|[\s>+~])([a-zA-Z][\w-]*)", s_no) if t != "*"])
    return (0, ids, classes, tags)


def _collect_rules(css: str) -> list[tuple[str, list[tuple[str, str, bool]]]]:
    """Parse CSS into (selector_group, [(prop, value, important)]) pairs."""
    out: list[tuple[str, list[tuple[str, str, bool]]]] = []

    def walk(nodes: list) -> None:
        for node in nodes:
            if len(out) >= MAX_RULES:
                return
            if node.type == "qualified-rule":
                sel = tinycss2.serialize(node.prelude).strip()
                decls = _parse_decls(node.content)
                if sel and decls:
                    out.append((sel, decls))
            elif node.type == "at-rule" and node.lower_at_keyword in ("media", "supports"):
                prelude = tinycss2.serialize(node.prelude).lower()
                if "print" in prelude and "screen" not in prelude:
                    continue
                if node.content:
                    walk(tinycss2.parse_rule_list(node.content, skip_comments=True, skip_whitespace=True))

    walk(tinycss2.parse_stylesheet(css, skip_comments=True, skip_whitespace=True))
    return out


def _parse_decls(content: list | str) -> list[tuple[str, str, bool]]:
    """Parse a declaration list, keeping only tracked properties."""
    decls = []
    for d in tinycss2.parse_declaration_list(content, skip_comments=True, skip_whitespace=True):
        if d.type != "declaration":
            continue
        name = d.lower_name
        if name in TRACKED:
            decls.append((name, tinycss2.serialize(d.value).strip(), bool(d.important)))
    return decls


def parse_color(value: str) -> Optional[RGBA | str]:
    """Parse a CSS colour. Returns RGBA, 'currentColor', 'inherit', or None."""
    v = value.strip()
    if v.lower() in ("inherit", "unset"):
        return "inherit"
    try:
        c = tinycss2.color3.parse_color(v)
    except Exception:  # noqa: BLE001 - tinycss2 can raise on odd input
        return None
    if c is None:
        return None
    if isinstance(c, str):
        return c
    return (c.red, c.green, c.blue, c.alpha)


def _background_color(value: str) -> Optional[RGBA]:
    """Find the colour inside a background or background-color value."""
    whole = parse_color(value)
    if isinstance(whole, tuple):
        return whole
    for token in tinycss2.parse_component_value_list(value):
        if token.type in ("whitespace", "comment"):
            continue
        if token.type == "function" and token.lower_name in ("url", "linear-gradient", "radial-gradient"):
            continue
        c = parse_color(tinycss2.serialize([token]))
        if isinstance(c, tuple):
            return c
    return None


def _font_size(value: str, parent_px: float) -> Optional[float]:
    """Resolve a font-size value to pixels."""
    v = value.strip().lower()
    if v in ("inherit", "unset"):
        return parent_px
    if v in FONT_KEYWORDS_PX:
        return FONT_KEYWORDS_PX[v]
    if v == "smaller":
        return parent_px / 1.2
    if v == "larger":
        return parent_px * 1.2
    m = _LENGTH_RE.match(v)
    if not m:
        return None
    num, unit = float(m.group(1)), (m.group(2) or "").lower()
    if unit == "px" or (unit == "" and num == 0):
        return num
    if unit == "pt":
        return num * 4.0 / 3.0
    if unit == "em":
        return num * parent_px
    if unit == "rem":
        return num * ROOT_FONT_PX
    if unit == "%":
        return num * parent_px / 100.0
    if unit in ("vw", "vh"):
        return num * 10.0  # assume a 1000px viewport; rough but deterministic
    return None


def blend(top: RGBA, bottom: RGBA) -> RGBA:
    """Alpha-composite `top` over an opaque `bottom`."""
    a = top[3]
    return (
        top[0] * a + bottom[0] * (1 - a),
        top[1] * a + bottom[1] * (1 - a),
        top[2] * a + bottom[2] * (1 - a),
        1.0,
    )


def relative_luminance(c: RGBA) -> float:
    """WCAG 2.x relative luminance."""
    def ch(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])


def contrast_ratio(fg: RGBA, bg: RGBA) -> float:
    """WCAG contrast ratio (1 to 21) of fg over an opaque bg."""
    fg_solid = blend(fg, bg)
    l1, l2 = relative_luminance(fg_solid), relative_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return round((hi + 0.05) / (lo + 0.05), 2)


class _TagIndex:
    """Index tags by id, class and name so each rule is only tested on plausible tags.

    For a selector like `.promo .box span`, the pool is narrowed to spans that
    sit under an element matching its most selective compound (`.promo`).
    A selector naming a class or id that is absent from the page matches nothing
    and is skipped without running soupsieve at all.
    """

    _SPLIT_RE = re.compile(r"\s*([>+~])\s*|\s+")

    def __init__(self, soup: BeautifulSoup) -> None:
        self.all: list[Tag] = soup.find_all(True)
        self.by_id: dict[str, list[Tag]] = {}
        self.by_class: dict[str, list[Tag]] = {}
        self.by_name: dict[str, list[Tag]] = {}
        for t in self.all:
            self.by_name.setdefault(t.name, []).append(t)
            tid = t.get("id")
            if isinstance(tid, str):
                self.by_id.setdefault(tid, []).append(t)
            classes = t.get("class") or []
            for c in classes if isinstance(classes, list) else str(classes).split():
                self.by_class.setdefault(c, []).append(t)

    def _compound_pool(self, compound: str) -> Optional[list[Tag]]:
        """Tags matching a compound's id/class/name hints; None means 'no hint'."""
        ids = re.findall(r"#([\w-]+)", compound)
        if ids:
            return self.by_id.get(ids[0], [])
        classes = re.findall(r"\.([\w-]+)", compound)
        if classes:
            return min((self.by_class.get(c, []) for c in classes), key=len)
        name = re.match(r"^([a-zA-Z][\w-]*)", compound)
        if name:
            return self.by_name.get(name.group(1).lower(), [])
        return None

    def candidates(self, selector: str) -> list[Tag]:
        """Tags that could match `selector` (a superset; soupsieve confirms)."""
        plain = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", selector).strip()
        tokens = [t for t in self._SPLIT_RE.split(plain) if t]
        compounds = [t for t in tokens if t not in (">", "+", "~")]
        if not compounds:
            return self.all
        pools = [self._compound_pool(c) for c in compounds]
        if any(p is not None and not p for p in pools):
            return []  # a required id/class/tag is absent from the page
        last_pool = pools[-1] if pools[-1] is not None else self.all
        if "+" in tokens or "~" in tokens or len(compounds) == 1:
            return last_pool
        k = min(range(len(compounds) - 1), key=lambda i: len(pools[i]) if pools[i] is not None else 1 << 30)
        anchors = pools[k]
        if anchors is None or len(anchors) >= len(last_pool):
            return last_pool
        allowed = {id(t) for t in last_pool}
        seen: set[int] = set()
        out: list[Tag] = []
        for a in anchors:
            for d in a.find_all(True):
                if id(d) in allowed and id(d) not in seen:
                    seen.add(id(d))
                    out.append(d)
        return out


_SIMPLE_COMPOUND_RE = re.compile(r"^(?P<name>[a-zA-Z][\w-]*)?(?P<rest>(?:[.#][\w-]+)*)$")


@lru_cache(maxsize=4096)
def _compile(selector: str):
    return soupsieve.compile(selector)


def _simple_hits(selector: str, pool: list[Tag]) -> Optional[list[Tag]]:
    """Match `tag.cls#id`-style selectors without soupsieve; None if not simple."""
    m = _SIMPLE_COMPOUND_RE.match(selector)
    if not m or not (m.group("name") or m.group("rest")):
        return None
    name = (m.group("name") or "").lower()
    classes = re.findall(r"\.([\w-]+)", m.group("rest"))
    ids = re.findall(r"#([\w-]+)", m.group("rest"))
    out = []
    for t in pool:
        if name and t.name != name:
            continue
        tc = t.get("class") or []
        tc = tc if isinstance(tc, list) else str(tc).split()
        if any(c not in tc for c in classes) or any(t.get("id") != i for i in ids):
            continue
        out.append(t)
    return out


def compute_styles(soup: BeautifulSoup, css: str, warnings: Optional[list[str]] = None) -> dict[int, Style]:
    """Resolve styles for every tag. Returns a dict keyed by id(tag).

    If a safety cap is hit, a message is appended to `warnings`.
    """
    matched: dict[int, list[_Decl]] = {}
    order = 0
    index = _TagIndex(soup)
    rules = _collect_rules(css)
    if len(rules) >= MAX_RULES and warnings is not None:
        warnings.append(f"Stylesheet has more than {MAX_RULES} rules; later rules were ignored.")
    checks = 0
    for group, decls in rules:
        if checks > MAX_MATCH_CHECKS:
            if warnings is not None:
                warnings.append("CSS is very large; some rules were skipped, so font sizes and "
                                "contrast may be approximate.")
            break
        for sel in group.split(","):
            sel = sel.strip()
            if not sel or _UNSUPPORTED_SELECTOR_RE.search(sel):
                continue
            pool = index.candidates(sel)
            if not pool:
                continue
            checks += len(pool)
            try:
                hits = _simple_hits(sel, pool)
                if hits is None:
                    compiled = _compile(sel)
                    hits = [t for t in pool if compiled.match(t)]
            except Exception:  # noqa: BLE001 - soupsieve rejects some valid CSS
                log.debug("skipping unsupported selector %r", sel)
                continue
            spec = specificity(sel)
            for tag in hits:
                bucket = matched.setdefault(id(tag), [])
                for name, value, imp in decls:
                    order += 1
                    bucket.append(_Decl(imp, spec, order, name, value))

    for tag in soup.find_all(style=True):
        style_attr = tag.get("style")
        if not isinstance(style_attr, str):
            continue
        bucket = matched.setdefault(id(tag), [])
        for name, value, imp in _parse_decls(style_attr):
            order += 1
            bucket.append(_Decl(imp, (1, 0, 0, 0), order, name, value))

    root = Style(color=BLACK, background=WHITE, font_size_px=ROOT_FONT_PX,
                 display="block", visibility="visible", opacity=1.0, contrast=21.0, visible=True,
                 displayed=True)
    styles: dict[int, Style] = {}

    def resolve(tag: Tag, parent: Style) -> None:
        win: dict[str, str] = {}
        for d in sorted(matched.get(id(tag), []), key=lambda d: (d.important, d.specificity, d.order)):
            win[d.name] = d.value
        styles[id(tag)] = _apply(tag, win, parent)
        for child in tag.children:
            if isinstance(child, Tag):
                resolve(child, styles[id(tag)])

    for top in soup.children:
        if isinstance(top, Tag):
            resolve(top, root)
    return styles


def _apply(tag: Tag, win: dict[str, str], parent: Style) -> Style:
    """Build one element's Style from its winning declarations and its parent."""
    font_px = parent.font_size_px * TAG_FONT_EM.get(tag.name, 1.0)
    if "font-size" in win:
        resolved = _font_size(win["font-size"], parent.font_size_px)
        if resolved is not None:
            font_px = resolved

    color = parent.color
    if "color" in win:
        c = parse_color(win["color"])
        if isinstance(c, tuple):
            color = c

    own_bg: Optional[RGBA] = None
    for prop in ("background", "background-color"):  # later key wins below
        if prop in win:
            bg = _background_color(win[prop])
            if bg is not None:
                own_bg = bg
    background = blend(own_bg, parent.background) if own_bg and own_bg[3] > 0 else parent.background

    display = win.get("display", "").strip().lower() or "inline"
    visibility = win.get("visibility", "").strip().lower() or parent.visibility
    if visibility in ("inherit", "unset"):
        visibility = parent.visibility

    opacity = parent.opacity
    if "opacity" in win:
        try:
            v = win["opacity"].strip()
            own = float(v[:-1]) / 100 if v.endswith("%") else float(v)
            opacity = parent.opacity * max(0.0, min(1.0, own))
        except ValueError:
            pass

    hidden_attr = tag.has_attr("hidden") or (
        tag.name == "input" and str(tag.get("type", "")).lower() == "hidden"
    )
    displayed = parent.displayed and display != "none" and not hidden_attr and tag.name not in HIDDEN_TAGS
    visible = (
        displayed
        and visibility not in ("hidden", "collapse")
        and opacity > 0.05
        and font_px > 0.5
    )
    effective_color = (color[0], color[1], color[2], color[3] * opacity)
    return Style(
        color=color,
        background=background,
        font_size_px=round(font_px, 2),
        display=display,
        visibility=visibility,
        opacity=round(opacity, 3),
        contrast=contrast_ratio(effective_color, background),
        visible=visible,
        displayed=displayed,
    )
