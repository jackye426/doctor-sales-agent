"""Load suggested doctors JSON and resolve a doctor by normalizedName or email."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import SUGGESTED_DOCTORS_PATH


def load_suggested_doctors() -> list[dict[str, Any]]:
    """Load suggested doctors JSON and return the doctors list."""
    path = Path(SUGGESTED_DOCTORS_PATH)
    if not path.exists():
        raise FileNotFoundError(f"Suggested doctors file not found: {SUGGESTED_DOCTORS_PATH}")
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    doctors = data.get("doctors", [])
    if not isinstance(doctors, list):
        raise ValueError("Expected 'doctors' to be a list")
    return doctors


def is_docmap_network(doc: dict[str, Any]) -> bool:
    """True if this doctor is labeled as part of the DocMap network (we do not write onboarding emails for them)."""
    return bool(doc.get("partOfDocMapNetwork") is True)


def resolve_doctor(doctors: list[dict[str, Any]], identifier: str) -> dict[str, Any] | None:
    """
    Resolve identifier to a suggested doctor. identifier can be:
    - email (case-insensitive match)
    - normalizedName (case-insensitive match, or fuzzy later by caller)
    Returns the first matching doctor or None.
    """
    ident_lower = identifier.strip().lower()
    for d in doctors:
        email = (d.get("email") or "").strip().lower()
        if email and email == ident_lower:
            return d
        norm = (d.get("normalizedName") or "").strip().lower()
        if norm == ident_lower:
            return d
    return None


def resolve_doctor_fuzzy(doctors: list[dict[str, Any]], identifier: str) -> dict[str, Any] | None:
    """Like resolve_doctor but also try fuzzy match on normalizedName."""
    doc = resolve_doctor(doctors, identifier)
    if doc is not None:
        return doc
    from rapidfuzz import fuzz
    ident_lower = identifier.strip().lower()
    best: tuple[float, dict[str, Any]] | None = None
    for d in doctors:
        norm = (d.get("normalizedName") or "").strip().lower()
        if not norm:
            continue
        score = fuzz.ratio(ident_lower, norm)
        if best is None or score > best[0]:
            best = (score, d)
    from .config import FUZZY_THRESHOLD
    if best and best[0] >= FUZZY_THRESHOLD:
        return best[1]
    return None
