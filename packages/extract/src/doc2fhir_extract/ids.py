"""Deterministic ids: the same document + span + kind always gives the same id."""

from __future__ import annotations

import hashlib


def finding_id(document_id: str, page: int, start: int, end: int, kind: str, key: str) -> str:
    raw = f"{document_id}:{page}:{start}:{end}:{kind}:{key}"
    return hashlib.sha256(raw.encode()).hexdigest()[:24]
