"""Tiny on-disk JSON cache keyed by content hash.

Used for every embedding call (Stage 3) and LLM call (Stage 4), so the same
input is never sent twice. Location: $FAIRCLICK_CACHE_DIR or ./.cache
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Optional


def content_hash(*parts: str) -> str:
    """Stable sha256 over the given strings (separator-safe)."""
    h = hashlib.sha256()
    for p in parts:
        b = p.encode("utf-8")
        h.update(len(b).to_bytes(8, "big"))
        h.update(b)
    return h.hexdigest()


class DiskCache:
    """JSON values stored at <root>/<namespace>/<ab>/<hash>.json."""

    def __init__(self, root: Optional[str | Path] = None, namespace: str = "default") -> None:
        base = Path(root or os.environ.get("FAIRCLICK_CACHE_DIR", ".cache"))
        self.dir = base / namespace
        self.hits = 0
        self.misses = 0

    def _path(self, key: str) -> Path:
        return self.dir / key[:2] / f"{key}.json"

    def get(self, key: str) -> Optional[Any]:
        """Cached value, or None (missing or unreadable)."""
        p = self._path(key)
        try:
            with p.open(encoding="utf-8") as fh:
                value = json.load(fh)
        except (OSError, ValueError):
            self.misses += 1
            return None
        self.hits += 1
        return value

    def set(self, key: str, value: Any) -> None:
        """Write atomically (temp file + rename)."""
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(value, fh)
            os.replace(tmp, p)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
