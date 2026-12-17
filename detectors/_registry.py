"""Detector plug-in registry.

A detector is a function decorated with @register_detector(name, severity).
Any module placed in detectors/ (name not starting with "_") is imported
by discover(), which runs the decorator and registers it. Nothing else
needs to change to add a detector.

Page-scope detectors receive one Page. Journey-scope detectors receive
the whole Journey (needed for cross-page checks such as drip pricing)
and must set Candidate.page_id themselves.
"""
from __future__ import annotations

import hashlib
import importlib
import inspect
import logging
import pkgutil
import re
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterator, Optional, Union

from scanner.models import Journey, Page

log = logging.getLogger(__name__)

SCOPES = ("page", "journey")
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass
class Candidate:
    """A possible dark-pattern location found by a detector. Not a verdict."""

    element_id: str
    selector: str
    text: str
    signal: str
    """Short machine-readable reason, e.g. 'checked_addon_near_price'."""
    context: str = ""
    page_id: str = ""
    detector: str = ""
    candidate_id: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    """Optional extra facts (amounts, contrast ratio ...) for later stages."""

    def to_dict(self) -> dict[str, Any]:
        """Plain dict for JSON output."""
        return {
            "candidate_id": self.candidate_id, "detector": self.detector, "page_id": self.page_id,
            "element_id": self.element_id, "selector": self.selector, "text": self.text,
            "signal": self.signal, "context": self.context, "evidence": dict(self.evidence),
        }


@dataclass(frozen=True)
class DetectorSpec:
    """Registry entry for one detector."""

    name: str
    severity: float
    func: Callable[..., list[Candidate]]
    scope: str = "page"
    description: str = ""
    module: str = ""


@dataclass(frozen=True)
class DetectorIssue:
    """A detector that crashed or returned something invalid. Logged, not fatal."""

    detector: str
    page_id: str
    message: str


@dataclass
class RunResult:
    """Output of running every detector over a journey."""

    candidates: list[Candidate]
    issues: list[DetectorIssue]


class DuplicateDetectorError(ValueError):
    """Two different functions tried to register the same detector name."""


class DetectorRegistry:
    """Holds detector specs, discovers plug-in modules and runs them."""

    def __init__(self) -> None:
        self._specs: dict[str, DetectorSpec] = {}
        self.discover_errors: dict[str, str] = {}

    # ---------------------------------------------------------- registration
    def register(self, name: str, severity: Union[int, float], scope: str = "page",
                 description: str = "") -> Callable[[Callable], Callable]:
        """Decorator: register `detect(page) -> list[Candidate]` under `name`."""
        if not _NAME_RE.match(name or ""):
            raise ValueError(f"Detector name must be snake_case, got {name!r}")
        if isinstance(severity, bool) or not isinstance(severity, (int, float)) or severity <= 0:
            raise ValueError(f"Detector severity must be a positive number, got {severity!r}")
        if scope not in SCOPES:
            raise ValueError(f"Detector scope must be one of {SCOPES}, got {scope!r}")

        def decorator(func: Callable) -> Callable:
            if len(inspect.signature(func).parameters) != 1:
                raise TypeError(f"Detector {name!r} must take exactly one argument (page or journey)")
            old = self._specs.get(name)
            if old is not None and (old.module, old.func.__qualname__) != (func.__module__, func.__qualname__):
                raise DuplicateDetectorError(
                    f"Detector name {name!r} already registered by {old.module}.{old.func.__qualname__}"
                )
            doc = description or (inspect.getdoc(func) or "").split("\n")[0]
            self._specs[name] = DetectorSpec(name, float(severity), func, scope, doc, func.__module__)
            return func

        return decorator

    # ---------------------------------------------------------- lookup
    def names(self) -> list[str]:
        """Registered detector names, sorted."""
        return sorted(self._specs)

    def get(self, name: str) -> Optional[DetectorSpec]:
        """Spec for a detector name, or None."""
        return self._specs.get(name)

    def specs(self) -> list[DetectorSpec]:
        """All specs, sorted by name."""
        return [self._specs[n] for n in self.names()]

    def __contains__(self, name: object) -> bool:
        return name in self._specs

    def __len__(self) -> int:
        return len(self._specs)

    # ---------------------------------------------------------- discovery
    def discover(self, package: str = "detectors") -> list[str]:
        """Import every public module in `package`. Returns imported module names.

        A module that fails to import is recorded in `discover_errors` and
        skipped, so one broken plug-in cannot take the scanner down.
        """
        importlib.invalidate_caches()
        pkg = importlib.import_module(package)
        imported = []
        for info in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda i: i.name):
            if info.name.startswith("_") or info.name.startswith("test"):
                continue
            full = f"{package}.{info.name}"
            try:
                importlib.import_module(full)
                imported.append(full)
                self.discover_errors.pop(full, None)
            except Exception as exc:  # noqa: BLE001 - isolate broken plug-ins
                self.discover_errors[full] = f"{type(exc).__name__}: {exc}"
                log.warning("detector module %s failed to import: %s", full, exc)
        return imported

    @contextmanager
    def isolated(self) -> Iterator["DetectorRegistry"]:
        """Temporarily snapshot the registry (for tests); restores on exit."""
        saved, saved_err = dict(self._specs), dict(self.discover_errors)
        try:
            yield self
        finally:
            self._specs, self.discover_errors = saved, saved_err

    # ---------------------------------------------------------- running
    def run(self, journey: Union[Journey, Page], only: Optional[list[str]] = None) -> RunResult:
        """Run detectors. Deterministic order and ids.

        Given a Journey, page-scope detectors run on every page. Given a single
        Page, they run on that page only; journey-scope detectors still see the
        page's journey (or a one-page journey if it has none).
        """
        only_page: Optional[Page] = None
        if isinstance(journey, Page):
            only_page = journey
            journey = journey.journey or Journey(pages=[journey])
        specs = [s for s in self.specs() if only is None or s.name in only]
        page_rank = {p.page_id: i for i, p in enumerate(journey.pages)}
        found: dict[str, Candidate] = {}
        issues: list[DetectorIssue] = []

        def accept(spec: DetectorSpec, raw: Any, default_page: Optional[Page]) -> None:
            if not isinstance(raw, list):
                issues.append(DetectorIssue(spec.name, default_page.page_id if default_page else "",
                                            f"returned {type(raw).__name__}, expected list"))
                return
            for c in raw:
                if not isinstance(c, Candidate):
                    issues.append(DetectorIssue(spec.name, "", f"returned non-Candidate {type(c).__name__}"))
                    continue
                pid = c.page_id or (default_page.page_id if default_page else "")
                page = journey.page(pid)
                elem = page.element(c.element_id) if page else None
                if elem is None:
                    issues.append(DetectorIssue(spec.name, pid, f"unknown element_id {c.element_id!r}"))
                    continue
                digest = hashlib.sha1(f"{spec.name}|{c.element_id}|{c.signal}".encode()).hexdigest()[:8]
                cand = replace(c, page_id=pid, detector=spec.name, selector=c.selector or elem.selector,
                               candidate_id=f"{spec.name}:{digest}")
                found.setdefault(cand.candidate_id, cand)

        for spec in specs:
            targets: list[tuple[Any, Optional[Page]]] = (
                [(p, p) for p in journey.pages
                 if (only_page is None or p is only_page) and not p.snapshot_of]  # re-scan copies: compare only
                if spec.scope == "page" else [(journey, None)]
            )
            for target, page in targets:
                try:
                    accept(spec, spec.func(target), page)
                except Exception as exc:  # noqa: BLE001 - isolate broken detectors
                    issues.append(DetectorIssue(spec.name, page.page_id if page else "",
                                                f"{type(exc).__name__}: {exc}"))
                    log.warning("detector %s failed: %s", spec.name, exc)

        def sort_key(c: Candidate) -> tuple:
            page = journey.page(c.page_id)
            elem = page.element(c.element_id) if page else None
            return (page_rank.get(c.page_id, 0), elem.order if elem else 0, c.detector, c.signal)

        return RunResult(sorted(found.values(), key=sort_key), issues)


default_registry = DetectorRegistry()
register_detector = default_registry.register


def discover_detectors(package: str = "detectors") -> list[str]:
    """Discover plug-ins into the default registry."""
    return default_registry.discover(package)


def run_detectors(journey: Union[Journey, Page], only: Optional[list[str]] = None) -> RunResult:
    """Discover (idempotent) and run all registered detectors."""
    discover_detectors()
    return default_registry.run(journey, only)
