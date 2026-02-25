"""Email history: load/save data/email_history.json; get/update per doctor_key."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import HISTORY_PATH


def _ensure_dir() -> None:
    Path(HISTORY_PATH).parent.mkdir(parents=True, exist_ok=True)


def load_history() -> dict[str, Any]:
    """Load full history JSON. Returns { \"doctors\": { ... } }."""
    _ensure_dir()
    path = Path(HISTORY_PATH)
    if not path.exists():
        return {"doctors": {}}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if "doctors" not in data:
        data["doctors"] = {}
    return data


def save_history(data: dict[str, Any]) -> None:
    """Write full history JSON."""
    _ensure_dir()
    with open(HISTORY_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def _default_entry() -> dict[str, Any]:
    return {
        "email": None,
        "normalized_name": "",
        "primary_specialty": None,
        "status": "active",
        "converted_at": None,
        "converted_note": None,
        "dnc_reason": None,
        "dnc_at": None,
        "dnc_note": None,
        "ignored_replies": [],
        "replied_at": None,
        "reply_message_id": None,
        "reply_from": None,
        "last_sent_at": None,
        "recommendation_count_at_send": None,
        "last_subject": None,
        "sent_emails": [],
        "drafts": [],
    }


def _normalize_entry(entry: dict[str, Any]) -> None:
    """Ensure entry has all default fields (for old history files)."""
    default = _default_entry()
    for k, v in default.items():
        if k not in entry:
            entry[k] = v


def get_doctor_entry(doctor_key: str) -> dict[str, Any]:
    """Get or create entry for doctor_key. Does not save; entry is in-memory only until another fn saves."""
    data = load_history()
    doctors = data["doctors"]
    if doctor_key not in doctors:
        doctors[doctor_key] = _default_entry().copy()
    else:
        _normalize_entry(doctors[doctor_key])
    return doctors[doctor_key]


def ensure_doctor_metadata(
    doctor_key: str,
    *,
    email: str | None = None,
    normalized_name: str | None = None,
    primary_specialty: str | None = None,
) -> None:
    """Set email, normalized_name, primary_specialty on entry if provided (for new entries)."""
    data = load_history()
    entry = data["doctors"].setdefault(doctor_key, _default_entry().copy())
    if email is not None:
        entry["email"] = email
    if normalized_name is not None:
        entry["normalized_name"] = normalized_name
    if primary_specialty is not None:
        entry["primary_specialty"] = primary_specialty
    save_history(data)


def append_draft(
    doctor_key: str,
    subject: str,
    body: str,
    *,
    recos_at_draft_time: int | None = None,
    gmail_draft_id: str | None = None,
    gmail_thread_id: str | None = None,
    gmail_error: str | None = None,
) -> int:
    """
    Append a draft to doctor's drafts list. Does NOT update last_sent_at.
    Create draft record first (plan: history first, then Gmail).
    Returns index of the new draft (for reference).
    """
    data = load_history()
    entry = data["doctors"].setdefault(doctor_key, _default_entry().copy())
    created_at = datetime.utcnow().isoformat() + "Z"
    draft = {
        "created_at": created_at,
        "subject": subject,
        "body": body,
        "recos_at_draft_time": recos_at_draft_time,
    }
    if gmail_draft_id is not None:
        draft["gmail_draft_id"] = gmail_draft_id
    if gmail_thread_id is not None:
        draft["gmail_thread_id"] = gmail_thread_id
    if gmail_error is not None:
        draft["gmail_error"] = gmail_error
    entry.setdefault("drafts", []).append(draft)
    save_history(data)
    return len(entry["drafts"]) - 1


def update_last_draft(
    doctor_key: str,
    *,
    gmail_draft_id: str | None = None,
    gmail_thread_id: str | None = None,
    gmail_error: str | None = None,
) -> None:
    """Update the most recently appended draft with Gmail fields (after create_draft attempt)."""
    data = load_history()
    if doctor_key not in data["doctors"]:
        raise KeyError(f"No history entry for doctor_key: {doctor_key}")
    drafts = data["doctors"][doctor_key].get("drafts", [])
    if not drafts:
        return
    d = drafts[-1]
    if gmail_draft_id is not None:
        d["gmail_draft_id"] = gmail_draft_id
    if gmail_thread_id is not None:
        d["gmail_thread_id"] = gmail_thread_id
    if gmail_error is not None:
        d["gmail_error"] = gmail_error
    save_history(data)


def mark_sent(
    doctor_key: str,
    draft_index: int,
    subject: str,
    body: str,
    current_recommendation_count: int,
    summary: str = "",
) -> None:
    """
    Move draft at draft_index into sent_emails and set last_sent_at, recommendation_count_at_send, last_subject.
    Uses draft.recos_at_draft_time if present, else current_recommendation_count.
    """
    data = load_history()
    if doctor_key not in data["doctors"]:
        raise KeyError(f"No history entry for doctor_key: {doctor_key}")
    entry = data["doctors"][doctor_key]
    drafts = entry.get("drafts", [])
    if draft_index < 0 or draft_index >= len(drafts):
        raise IndexError(f"Invalid draft_index {draft_index} (have {len(drafts)} drafts)")
    draft = drafts.pop(draft_index)
    sent_at = datetime.utcnow().isoformat() + "Z"
    subj = subject or draft.get("subject", "")
    b = body or draft.get("body", "")
    recos = draft.get("recos_at_draft_time")
    if recos is not None:
        current_recommendation_count = recos
    entry.setdefault("sent_emails", []).append(
        {
            "draft_subject": draft.get("subject", ""),
            "draft_body": draft.get("body", ""),
            "sent_subject_actual": subj,
            "sent_body_actual": b,
            "sent_message_id": None,
            "sent_at": sent_at,
            "gmail_thread_id": draft.get("gmail_thread_id"),
            "summary": summary or "",
        }
    )
    entry["last_sent_at"] = sent_at
    entry["recommendation_count_at_send"] = current_recommendation_count
    entry["last_subject"] = subj
    entry["drafts"] = drafts
    save_history(data)


def move_draft_to_sent_with_actual(
    doctor_key: str,
    draft_index: int,
    *,
    sent_subject_actual: str,
    sent_body_actual: str,
    sent_message_id: str,
    sent_at: str,
    change_percent: int | None = None,
    edit_bucket: str | None = None,
) -> None:
    """
    Used by sync: move draft at draft_index to sent_emails with actual Gmail content.
    Sets last_sent_at, recommendation_count_at_send from draft.recos_at_draft_time, last_subject.
    """
    data = load_history()
    if doctor_key not in data["doctors"]:
        raise KeyError(f"No history entry for doctor_key: {doctor_key}")
    entry = data["doctors"][doctor_key]
    drafts = entry.get("drafts", [])
    if draft_index < 0 or draft_index >= len(drafts):
        raise IndexError(f"Invalid draft_index {draft_index} (have {len(drafts)} drafts)")
    draft = drafts.pop(draft_index)
    recos = draft.get("recos_at_draft_time")
    if recos is None:
        recos = 0
    sent_record = {
        "draft_subject": draft.get("subject", ""),
        "draft_body": draft.get("body", ""),
        "sent_subject_actual": sent_subject_actual,
        "sent_body_actual": sent_body_actual,
        "sent_message_id": sent_message_id,
        "sent_at": sent_at,
        "gmail_thread_id": draft.get("gmail_thread_id"),
        "summary": "",
    }
    if change_percent is not None:
        sent_record["change_percent"] = change_percent
    if edit_bucket is not None:
        sent_record["edit_bucket"] = edit_bucket
    entry.setdefault("sent_emails", []).append(sent_record)
    entry["last_sent_at"] = sent_at
    entry["recommendation_count_at_send"] = recos
    entry["last_subject"] = sent_subject_actual
    entry["drafts"] = drafts
    save_history(data)


def mark_converted(doctor_key: str, note: str | None = None) -> None:
    """Set status=converted, converted_at=now(), converted_note (optional)."""
    data = load_history()
    if doctor_key not in data["doctors"]:
        raise KeyError(f"No history entry for doctor_key: {doctor_key}")
    entry = data["doctors"][doctor_key]
    entry["status"] = "converted"
    entry["converted_at"] = datetime.utcnow().isoformat() + "Z"
    if note is not None:
        entry["converted_note"] = note
    save_history(data)


def mark_dnc(doctor_key: str, note: str | None = None) -> None:
    """Set status=do_not_contact, dnc_at=now(), dnc_note (optional)."""
    data = load_history()
    if doctor_key not in data["doctors"]:
        raise KeyError(f"No history entry for doctor_key: {doctor_key}")
    entry = data["doctors"][doctor_key]
    entry["status"] = "do_not_contact"
    entry["dnc_at"] = datetime.utcnow().isoformat() + "Z"
    if note is not None:
        entry["dnc_note"] = note
    save_history(data)


def set_bounce_dnc(doctor_key: str) -> None:
    """Set status=do_not_contact, dnc_reason=bounce, dnc_at=now()."""
    data = load_history()
    if doctor_key not in data["doctors"]:
        raise KeyError(f"No history entry for doctor_key: {doctor_key}")
    entry = data["doctors"][doctor_key]
    entry["status"] = "do_not_contact"
    entry["dnc_reason"] = "bounce"
    entry["dnc_at"] = datetime.utcnow().isoformat() + "Z"
    save_history(data)


def append_ignored_reply(
    doctor_key: str,
    *,
    received_at: str,
    delta_seconds: int,
    from_addr: str,
    subject: str,
    message_id: str,
    thread_id: str,
    related_sent_message_id: str,
) -> None:
    """Append one entry to doctor's ignored_replies[]."""
    data = load_history()
    if doctor_key not in data["doctors"]:
        return
    entry = data["doctors"][doctor_key]
    entry.setdefault("ignored_replies", []).append({
        "received_at": received_at,
        "delta_seconds": delta_seconds,
        "from": from_addr,
        "subject": subject,
        "message_id": message_id,
        "thread_id": thread_id,
        "related_sent_message_id": related_sent_message_id,
    })
    save_history(data)


def set_replied(
    doctor_key: str,
    replied_at: str,
    reply_message_id: str | None = None,
    reply_from: str | None = None,
) -> bool:
    """Set replied_at (first real reply only). Returns True if updated."""
    data = load_history()
    if doctor_key not in data["doctors"]:
        return False
    entry = data["doctors"][doctor_key]
    if entry.get("replied_at"):
        return False
    entry["replied_at"] = replied_at
    if reply_message_id is not None:
        entry["reply_message_id"] = reply_message_id
    if reply_from is not None:
        entry["reply_from"] = reply_from
    save_history(data)
    return True


def get_last_sent_bodies(doctor_key: str, count: int = 3) -> list[str]:
    """Return last 1--3 sent email bodies for repetition avoidance."""
    data = load_history()
    entry = data["doctors"].get(doctor_key)
    if not entry:
        return []
    sent = entry.get("sent_emails", [])
    bodies = []
    for s in sent[-count:]:
        b = s.get("sent_body_actual") or s.get("body", "")
        if b:
            bodies.append(b)
    return bodies
