"""Practitioner dataset: stream load, adaptive extraction, index by name/email/id, matching."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .config import PRACTITIONERS_PATH, FUZZY_THRESHOLD

# Email-like pattern (simple)
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def _is_email_like(s: str) -> bool:
    return bool(s and EMAIL_RE.match(s.strip()))


def _normalise_name(record: dict[str, Any]) -> str:
    """Build normalised full name from record (adaptive)."""
    # Prefer first_name + last_name, else name
    first = (record.get("first_name") or "").strip()
    last = (record.get("last_name") or "").strip()
    if first or last:
        return " ".join([first, last]).strip().lower()
    name = (record.get("name") or "").strip()
    if name:
        return name.lower()
    return ""


def _extract_primary_specialty(record: dict[str, Any]) -> str | None:
    """Primary specialty from dataset (do not invent). Prefer specialty, then first of specialties[]."""
    v = record.get("specialty")
    if isinstance(v, str) and v.strip():
        return v.strip()
    arr = record.get("specialties")
    if isinstance(arr, list) and arr and isinstance(arr[0], str):
        return arr[0].strip()
    return None


def _extract_id(record: dict[str, Any]) -> str | None:
    """Stable id: gmc_number, id, or similar."""
    for key in ("gmc_number", "id", "gmc", "registration_number"):
        v = record.get(key)
        if v is not None and str(v).strip():
            return str(v).strip()
    return None


def _extract_emails(record: dict[str, Any]) -> list[str]:
    """All email-like values from record (adaptive)."""
    emails: list[str] = []
    for k, v in record.items():
        if "email" in k.lower() or "mail" in k.lower():
            if isinstance(v, str) and _is_email_like(v):
                emails.append(v.strip().lower())
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, dict):
                    for k2, v2 in item.items():
                        if "email" in k2.lower() and isinstance(v2, str) and _is_email_like(v2):
                            emails.append(v2.strip().lower())
    return list(dict.fromkeys(emails))


def extract_minimal_profile(record: dict[str, Any], *, keys_observed: set[str] | None = None) -> dict[str, Any]:
    """
    Extract normalised practitioner profile for prompting. Adaptive: no fixed schema.
    Fills keys_observed with top-level keys seen.
    """
    if keys_observed is not None:
        keys_observed.update(record.keys())
    name = (record.get("name") or "").strip()
    title = (record.get("title") or "").strip()
    last_name = (record.get("last_name") or "").strip()
    first_name = (record.get("first_name") or "").strip()
    primary_specialty = _extract_primary_specialty(record)
    # Specialties / clinical_interests / areas_of_interest
    specialties = record.get("specialties")
    if isinstance(specialties, list):
        specialties = [str(x).strip() for x in specialties if x]
    else:
        specialties = []
    clinical = record.get("clinical_interests")
    if isinstance(clinical, str) and clinical.strip():
        clinical = [clinical.strip()]
    elif isinstance(clinical, list):
        clinical = [str(x).strip() for x in clinical if x]
    else:
        clinical = []
    areas = record.get("areas_of_interest") or []
    if isinstance(areas, list):
        areas = [str(x).strip() for x in areas if x]
    else:
        areas = []
    # Locations
    locations = record.get("locations") or []
    if isinstance(locations, list):
        loc_strs = []
        for loc in locations:
            if isinstance(loc, dict):
                parts = [loc.get("hospital"), loc.get("address"), loc.get("postcode")]
                loc_strs.append(", ".join(str(p) for p in parts if p))
            elif isinstance(loc, str):
                loc_strs.append(loc)
        locations = loc_strs
    else:
        locations = []
    # About (truncate)
    about = (record.get("about") or "").strip()
    if len(about) > 800:
        about = about[:797] + "..."
    # URLs
    urls = []
    for k, v in record.items():
        if "url" in k.lower() or "website" in k.lower():
            if isinstance(v, str) and v.strip():
                urls.append(v.strip())
    if record.get("profile_urls") and isinstance(record["profile_urls"], dict):
        for v in record["profile_urls"].values():
            if isinstance(v, str) and v.strip():
                urls.append(v.strip())
    emails = _extract_emails(record)
    stable_id = _extract_id(record)
    normalised_name = _normalise_name(record)
    return {
        "display_name": name or f"{title} {first_name} {last_name}".strip(),
        "title": title,
        "last_name": last_name,
        "first_name": first_name,
        "normalised_name": normalised_name,
        "primary_specialty": primary_specialty,
        "specialties": specialties,
        "clinical_interests": clinical,
        "areas_of_interest": areas,
        "locations": locations,
        "about": about,
        "profile_urls": urls[:5],
        "emails": emails,
        "stable_id": stable_id,
    }


def _detect_array_path(path: Path) -> str | None:
    """Detect top-level structure: if object, find key that holds array of records. Returns path like 'records.item' or 'item'."""
    import ijson
    with open(path, "rb") as f:
        parser = ijson.parse(f)
        for prefix, event, value in parser:
            if prefix == "" and event == "start_map":
                continue
            if prefix == "" and event == "map_key":
                # value is the key
                key = value
                # Next should be start_array
                break
            break
    # Try common keys
    with open(path, "rb") as f:
        parser = ijson.parse(f)
        for prefix, event, value in parser:
            if event == "map_key":
                key = value
                if key in ("records", "data", "practitioners", "items", "results"):
                    return f"{key}.item"
            if prefix and event == "start_array":
                return f"{prefix}.item" if "." not in prefix else f"{prefix}.item"
            if prefix == "" and event == "start_array":
                return "item"
    return None


def _open_json_skip_bom(path: Path):
    """Open file in binary; skip UTF-8 BOM if present so ijson can parse."""
    f = open(path, "rb")
    bom = f.read(3)
    if bom != b"\xef\xbb\xbf":
        f.seek(0)
    return f


def inspect_practitioners(path: str | None = None) -> dict[str, Any]:
    """
    Inspect practitioner JSON: schema (array/object), record count, sample keys, key frequency.
    """
    path = path or PRACTITIONERS_PATH
    p = Path(path)
    if not p.exists():
        return {"error": f"File not found: {path}", "record_count": 0}
    import ijson
    result: dict[str, Any] = {
        "path": str(p),
        "record_count": 0,
        "top_level_type": None,
        "array_path": None,
        "sample_keys": [],
        "key_frequency": {},
    }
    with _open_json_skip_bom(p) as f:
        parser = ijson.parse(f)
        for prefix, event, value in parser:
            if prefix == "" and event in ("start_array", "start_map"):
                result["top_level_type"] = "array" if event == "start_array" else "object"
                break
    # Determine array path: if object, look for "records" or first large array
    with _open_json_skip_bom(p) as f:
        it = ijson.items(f, "records.item")
        keys_union: dict[str, int] = {}
        sample_record: dict[str, Any] | None = None
        try:
            for i, rec in enumerate(it):
                if not isinstance(rec, dict):
                    continue
                result["record_count"] += 1
                if sample_record is None:
                    sample_record = rec
                    result["sample_keys"] = list(rec.keys())[:40]
                for k in rec.keys():
                    keys_union[k] = keys_union.get(k, 0) + 1
                if i >= 50000:
                    break
        except ijson.JSONError:
            pass
    if result["record_count"] == 0:
        # Try "item" for top-level array
        with _open_json_skip_bom(p) as f:
            try:
                for rec in ijson.items(f, "item"):
                    if isinstance(rec, dict):
                        result["record_count"] += 1
                        if sample_record is None:
                            sample_record = rec
                            result["sample_keys"] = list(rec.keys())[:40]
                        for k in rec.keys():
                            keys_union[k] = keys_union.get(k, 0) + 1
                    if result["record_count"] >= 50001:
                        break
            except ijson.JSONError:
                pass
        if result["record_count"]:
            result["array_path"] = "item"
    else:
        result["array_path"] = "records.item"
    result["key_frequency"] = dict(sorted(keys_union.items(), key=lambda x: -x[1])[:50])
    return result


def build_index(path: str | None = None) -> "PractitionerIndex":
    """Stream practitioner JSON and build index by email, id, normalised name. Returns PractitionerIndex."""
    path = path or PRACTITIONERS_PATH
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(path)
    import ijson
    index = PractitionerIndex()
    array_path = "records.item"
    try:
        with _open_json_skip_bom(p) as f:
            for rec in ijson.items(f, array_path):
                if not isinstance(rec, dict):
                    continue
                profile = extract_minimal_profile(rec, keys_observed=index.keys_observed)
                index.add(profile)
    except ijson.JSONError:
        with _open_json_skip_bom(p) as f:
            for rec in ijson.items(f, "item"):
                if not isinstance(rec, dict):
                    continue
                profile = extract_minimal_profile(rec, keys_observed=index.keys_observed)
                index.add(profile)
    return index


class PractitionerIndex:
    """Index of minimal profiles by email, id, normalised name. Supports fuzzy name match."""

    def __init__(self) -> None:
        self.by_email: dict[str, list[dict[str, Any]]] = {}
        self.by_id: dict[str, dict[str, Any]] = {}
        self.by_name: dict[str, list[dict[str, Any]]] = {}
        self.keys_observed: set[str] = set()

    def add(self, profile: dict[str, Any]) -> None:
        for email in profile.get("emails") or []:
            if email:
                self.by_email.setdefault(email, []).append(profile)
        pid = profile.get("stable_id")
        if pid:
            self.by_id[pid] = profile
        name = profile.get("normalised_name") or ""
        if name:
            self.by_name.setdefault(name, []).append(profile)

    def match(
        self,
        *,
        email: str | None = None,
        normalized_name: str | None = None,
        suggested_title: str | None = None,
    ) -> tuple[dict[str, Any] | None, str, float, int]:
        """
        Match by email > id > exact name > fuzzy name.
        Returns (profile_or_none, matched_by, confidence, candidates_count).
        """
        if email and email.strip():
            e = email.strip().lower()
            candidates = self.by_email.get(e, [])
            if candidates:
                best = self._pick_best_candidate(candidates, suggested_title)
                return (best, "email", 100.0, len(candidates))
        name = (normalized_name or "").strip().lower()
        if name:
            exact = self.by_name.get(name, [])
            if exact:
                best = self._pick_best_candidate(exact, suggested_title)
                return (best, "exact_name", 100.0, len(exact))
            from rapidfuzz import fuzz
            best_score = 0.0
            best_name: str | None = None
            for n in self.by_name:
                score = fuzz.ratio(name, n)
                if score >= FUZZY_THRESHOLD and score > best_score:
                    best_score = score
                    best_name = n
            if best_name is not None:
                candidates = self.by_name[best_name]
                best = self._pick_best_candidate(candidates, suggested_title)
                return (best, "fuzzy_name", best_score, len(candidates))
        return (None, "none", 0.0, 0)

    def _pick_best_candidate(
        self, candidates: list[dict[str, Any]], suggested_title: str | None
    ) -> dict[str, Any]:
        if len(candidates) == 1:
            return candidates[0]
        # Prefer matching primary specialty if suggested_title hints (e.g. "Consultant ... Endometriosis")
        if suggested_title:
            st_lower = suggested_title.lower()
            for c in candidates:
                spec = (c.get("primary_specialty") or "").lower()
                if spec and spec in st_lower:
                    return c
                for s in c.get("specialties") or []:
                    if s.lower() in st_lower:
                        return c
        # Else richest profile: has specialty, clinical_interests, locations, about
        def richness(p: dict[str, Any]) -> int:
            r = 0
            if p.get("primary_specialty"):
                r += 2
            r += len(p.get("clinical_interests") or [])
            r += len(p.get("specialties") or [])
            r += len(p.get("locations") or [])
            if (p.get("about") or "").strip():
                r += 1
            return r

        return max(candidates, key=richness)
