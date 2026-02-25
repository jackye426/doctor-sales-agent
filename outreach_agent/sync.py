"""
Sync: A) sent detection (draft→sent match by similarity), B) reply detection (2-min rule),
C) report, D) bounce detection.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from . import config
from .history import (
    append_ignored_reply,
    load_history,
    move_draft_to_sent_with_actual,
    set_bounce_dnc,
    set_replied,
)
from .suggested import is_docmap_network, load_suggested_doctors

# Minimum body similarity to match draft↔sent (plan: 0.55)
BODY_MATCH_THRESHOLD = 0.55

# Combined similarity: 0.2 * subject + 0.8 * body; if subject missing, body only
def _combined_similarity(draft_subject: str, draft_body: str, sent_subject: str, sent_body: str) -> tuple[float, float]:
    body_ratio = SequenceMatcher(None, draft_body or "", sent_body or "").ratio()
    if not (draft_subject or "").strip() or not (sent_subject or "").strip():
        return (body_ratio, body_ratio)
    subject_ratio = SequenceMatcher(None, (draft_subject or "").strip(), (sent_subject or "").strip()).ratio()
    combined = 0.2 * subject_ratio + 0.8 * body_ratio
    return (combined, body_ratio)


def _edit_metric(draft_body: str, sent_body: str) -> tuple[int, str]:
    ratio = SequenceMatcher(None, draft_body or "", sent_body or "").ratio()
    change_percent = round((1 - ratio) * 100)
    if change_percent < 10:
        bucket = "minor"
    elif change_percent <= 30:
        bucket = "medium"
    else:
        bucket = "major"
    return (change_percent, bucket)


def _parse_message_timestamp(msg: dict) -> str | None:
    """Prefer internalDate (ms), else parse Date header; return UTC ISO."""
    internal = msg.get("internalDate")
    if internal:
        try:
            ts = int(internal) / 1000.0
            dt = datetime.fromtimestamp(ts, tz=timezone.utc)
            return dt.isoformat().replace("+00:00", "Z")
        except Exception:
            pass
    for h in msg.get("payload", {}).get("headers", []) or []:
        if (h.get("name") or "").lower() == "date":
            # Could parse; for simplicity use internalDate when available
            break
    return None


def _get_body_plain(payload: dict) -> str:
    if not payload:
        return ""
    if payload.get("body", {}).get("data"):
        try:
            return base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", errors="replace")
        except Exception:
            pass
    for part in payload.get("parts", []) or []:
        if (part.get("mimeType") or "").lower() == "text/plain" and part.get("body", {}).get("data"):
            try:
                return base64.urlsafe_b64decode(part["body"]["data"]).decode("utf-8", errors="replace")
            except Exception:
                pass
    return ""


def _get_header(msg: dict, name: str) -> str:
    for h in (msg.get("payload") or {}).get("headers") or []:
        if (h.get("name") or "").lower() == name.lower():
            return (h.get("value") or "").strip()
    return ""


def _is_bounce(msg: dict) -> bool:
    from_addr = _get_header(msg, "From")
    subj = _get_header(msg, "Subject")
    if not from_addr and not subj:
        return False
    from_lower = from_addr.lower()
    if "mailer-daemon" in from_lower or "postmaster" in from_lower:
        return True
    if "undeliverable" in subj.lower() or "delivery status" in subj.lower():
        return True
    return False


def run_sync() -> dict[str, Any]:
    """
    Run full sync: A sent, B replies, C report, D bounce.
    Returns dict with sent_detected, replies_real, replies_ignored, eligible, bounces.
    """
    if not config.GOOGLE_CREDENTIALS_PATH or not Path(config.GOOGLE_CREDENTIALS_PATH).exists():
        return {"error": "Gmail not configured (set GOOGLE_CREDENTIALS_PATH to credentials JSON)", "sent_detected": [], "replies_real": 0, "replies_ignored": 0, "eligible": [], "bounces": []}
    try:
        from .gmail_client import get_gmail_service
        service = get_gmail_service()
    except Exception as e:
        return {"error": "Gmail failed: %s" % e, "sent_detected": [], "replies_real": 0, "replies_ignored": 0, "eligible": [], "bounces": []}
    if not service:
        return {"error": "Gmail not configured", "sent_detected": [], "replies_real": 0, "replies_ignored": 0, "eligible": [], "bounces": []}

    profile = service.users().getProfile(userId="me").execute()
    my_emails = {(profile.get("emailAddress") or "").strip().lower()}
    if not my_emails or not list(my_emails)[0]:
        my_emails = set()

    data = load_history()
    doctors_map = data.get("doctors", {})
    suggested = load_suggested_doctors()

    sent_detected: list[tuple[str, str]] = []
    replies_real = 0
    replies_ignored = 0
    bounces: list[str] = []

    # --- A) Sync sent status for drafts ---
    for doctor_key, entry in list(doctors_map.items()):
        drafts = entry.get("drafts", [])
        pending_indices = [i for i, d in enumerate(drafts) if d.get("gmail_thread_id")]
        if not pending_indices:
            continue
        thread_id = drafts[pending_indices[0]].get("gmail_thread_id")
        try:
            thread = service.users().threads().get(userId="me", id=thread_id, format="full").execute()
        except Exception:
            continue
        messages = thread.get("messages", [])
        draft_created_ats = {i: drafts[i].get("created_at") or "" for i in pending_indices}
        sent_msgs: list[dict] = []
        for m in messages:
            if "SENT" not in (m.get("labelIds") or []):
                continue
            from_addr = _get_header(m, "From")
            if from_addr and from_addr.lower() not in my_emails:
                continue
            sent_at = _parse_message_timestamp(m)
            if not sent_at:
                continue
            if any(sent_at > (draft_created_ats.get(i) or "") for i in pending_indices):
                sent_msgs.append(m)
        if not sent_msgs:
            continue
        matched: list[tuple[int, dict]] = []
        used_draft = set()
        for gmail_msg in sent_msgs:
            try:
                full = service.users().messages().get(userId="me", id=gmail_msg["id"], format="full").execute()
            except Exception:
                continue
            sent_subject = _get_header(full, "Subject")
            sent_body = _get_body_plain(full.get("payload") or {})
            sent_at = _parse_message_timestamp(full) or _parse_message_timestamp(gmail_msg)
            if not sent_at:
                continue
            best_i, best_body_ratio = None, -1.0
            for i in pending_indices:
                if i in used_draft:
                    continue
                draft = drafts[i]
                created = draft_created_ats.get(i) or ""
                if sent_at <= created:
                    continue
                combined, body_ratio = _combined_similarity(
                    draft.get("subject", ""), draft.get("body", ""),
                    sent_subject, sent_body,
                )
                if body_ratio >= BODY_MATCH_THRESHOLD and body_ratio > best_body_ratio:
                    best_i, best_body_ratio = i, body_ratio
            if best_i is not None:
                matched.append((best_i, full))
                used_draft.add(best_i)
            else:
                print("UNMATCHED_SENT_IN_THREAD: doctor_key=%s thread_id=%s" % (doctor_key, thread_id))
        for draft_idx, full in sorted(matched, key=lambda x: -x[0]):
            draft = drafts[draft_idx]
            sent_subject = _get_header(full, "Subject")
            sent_body = _get_body_plain(full.get("payload") or {})
            sent_at = _parse_message_timestamp(full)
            if not sent_at:
                continue
            change_pct, edit_bucket = _edit_metric(draft.get("body", ""), sent_body)
            move_draft_to_sent_with_actual(
                doctor_key,
                draft_idx,
                sent_subject_actual=sent_subject,
                sent_body_actual=sent_body,
                sent_message_id=full.get("id", ""),
                sent_at=sent_at,
                change_percent=change_pct,
                edit_bucket=edit_bucket,
            )
            sent_detected.append((doctor_key, full.get("id", "")))

    # Reload after sent moves
    data = load_history()
    doctors_map = data.get("doctors", {})

    # --- B) Sync replies ---
    for doctor_key, entry in list(doctors_map.items()):
        sent_emails = entry.get("sent_emails", [])
        with_thread = [(s.get("gmail_thread_id"), s.get("sent_at"), s.get("sent_message_id")) for s in sent_emails if s.get("gmail_thread_id") and s.get("sent_at")]
        if not with_thread:
            continue
        latest_by_thread: dict[str, tuple[str, str]] = {}
        for tid, sent_at, mid in with_thread:
            if tid and sent_at and (tid not in latest_by_thread or sent_at > latest_by_thread[tid][0]):
                latest_by_thread[tid] = (sent_at, mid or "")
        for thread_id, (ref_sent_at, ref_mid) in latest_by_thread.items():
            try:
                thread = service.users().threads().get(userId="me", id=thread_id, format="full").execute()
            except Exception:
                continue
            ref_ts = datetime.fromisoformat(ref_sent_at.replace("Z", "+00:00")) if ref_sent_at else None
            if not ref_ts:
                continue
            for m in thread.get("messages", []):
                if "SENT" in (m.get("labelIds") or []):
                    continue
                from_addr = _get_header(m, "From")
                if from_addr and from_addr.lower() in my_emails:
                    continue
                recv_at = _parse_message_timestamp(m)
                if not recv_at:
                    continue
                recv_ts = datetime.fromisoformat(recv_at.replace("Z", "+00:00"))
                delta_seconds = (recv_ts - ref_ts).total_seconds()
                if delta_seconds <= 120:
                    append_ignored_reply(
                        doctor_key,
                        received_at=recv_at,
                        delta_seconds=int(delta_seconds),
                        from_addr=from_addr,
                        subject=_get_header(m, "Subject"),
                        message_id=m.get("id", ""),
                        thread_id=thread_id,
                        related_sent_message_id=ref_mid,
                    )
                    replies_ignored += 1
                else:
                    if set_replied(doctor_key, recv_at, m.get("id"), from_addr):
                        replies_real += 1

    # --- D) Bounce: only if doctor email + SENT in thread + DSN ---
    data = load_history()
    doctors_map = data.get("doctors", {})
    for doctor_key, entry in list(doctors_map.items()):
        if (entry.get("status") or "active") != "active":
            continue
        doctor_email = (entry.get("email") or "").strip()
        if not doctor_email:
            continue
        sent_emails = entry.get("sent_emails", [])
        for s in sent_emails:
            tid = s.get("gmail_thread_id")
            if not tid:
                continue
            try:
                thread = service.users().threads().get(userId="me", id=tid, format="full").execute()
            except Exception:
                continue
            has_sent = any("SENT" in (m.get("labelIds") or []) for m in thread.get("messages", []))
            if not has_sent:
                continue
            for m in thread.get("messages", []):
                if _is_bounce(m):
                    set_bounce_dnc(doctor_key)
                    bounces.append(doctor_key)
                    break

    # --- C) Eligible list ---
    data = load_history()
    doctors_map = data.get("doctors", {})
    eligible = []

    def _find_suggested(doctor_key: str, entry: dict) -> dict | None:
        for d in suggested:
            if (d.get("email") or "").strip().lower() == doctor_key:
                return d
            if (entry.get("normalized_name") or "").strip().lower() == (d.get("normalizedName") or "").strip().lower():
                return d
        return None

    for doctor_key, entry in doctors_map.items():
        status = entry.get("status") or "active"
        if status != "active":
            continue
        doc = _find_suggested(doctor_key, entry)
        if doc is not None and is_docmap_network(doc):
            continue
        last_sent = entry.get("last_sent_at")
        rec_at_send = entry.get("recommendation_count_at_send")
        if last_sent:
            try:
                dt = datetime.fromisoformat(last_sent.replace("Z", "+00:00"))
                days = (datetime.now(timezone.utc) - dt).days
            except Exception:
                days = 0
            if days < config.COOLDOWN_DAYS:
                continue
            if doc is not None:
                tally = int(doc.get("whatsappTally") or 0)
                if rec_at_send is not None and tally <= rec_at_send:
                    continue
            eligible.append(doctor_key)
        else:
            if doc and int(doc.get("whatsappTally") or 0) >= 1:
                eligible.append(doctor_key)

    return {
        "sent_detected": sent_detected,
        "replies_real": replies_real,
        "replies_ignored": replies_ignored,
        "eligible": eligible,
        "bounces": bounces,
    }


def cmd_sync() -> int:
    """CLI sync command."""
    import sys
    result = run_sync()
    if result.get("error"):
        print(result["error"], file=sys.stderr)
        return 1
    sent = result.get("sent_detected", [])
    print("Sent detected: %d" % len(sent))
    for k, mid in sent:
        print("  %s (message_id=%s)" % (k, mid))
    print("Replies detected: %d real, %d ignored" % (result.get("replies_real", 0), result.get("replies_ignored", 0)))
    print("Eligible to email now: %s" % (result.get("eligible", [])))
    if result.get("bounces"):
        print("Bounces (set do_not_contact): %s" % result["bounces"])
    return 0
