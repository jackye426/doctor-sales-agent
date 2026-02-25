"""CLI: draft, mark-sent, inspect."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from typing import Any

from . import config
from .draft import generate_draft
from .history import (
    append_draft,
    ensure_doctor_metadata,
    get_doctor_entry,
    get_last_sent_bodies,
    load_history,
    mark_converted,
    mark_dnc,
    mark_sent,
    update_last_draft,
)
from .practitioners import build_index
from .suggested import is_docmap_network, load_suggested_doctors, resolve_doctor_fuzzy


# Draft skip reasons (consistent strings per plan)
SKIP_STATUS_BLOCKED = "status_blocked"
SKIP_COOLDOWN_ACTIVE = "cooldown_active"
SKIP_NO_NEW_RECOMMENDATIONS = "no_new_recommendations"
SKIP_NO_SIGNAL_FIRST_CONTACT = "no_signal_first_contact"
SKIP_DOCMAP_NETWORK = "docmap_network"


def _doctor_key(suggested: dict[str, Any], practitioner: dict[str, Any] | None) -> str:
    """doctor_key: email > id:stable_id > normalizedName|primary_specialty."""
    email = (suggested.get("email") or "").strip()
    if email:
        return email.lower()
    if practitioner:
        sid = practitioner.get("stable_id")
        if sid:
            return f"id:{sid}"
        spec = (practitioner.get("primary_specialty") or "").strip().lower().replace(" ", "_") or "unknown"
        norm = (suggested.get("normalizedName") or "").strip().lower()
        return f"{norm}|{spec}"
    norm = (suggested.get("normalizedName") or "").strip().lower()
    return f"{norm}|unknown"


def resolve_doctor_key(
    identifier: str,
    doctors: list[dict[str, Any]],
    history_doctors: dict[str, Any],
    index: Any = None,
) -> tuple[str, dict[str, Any] | None]:
    """
    Resolve identifier to (doctor_key, suggested_doc).
    Same order everywhere (draft, mark-converted, mark-dnc, sync):
    1. If input contains "@" -> key = lower(email); find in suggested or use as key.
    2. Else if exact key in history -> use it; find suggested doc by email/normalized_name.
    3. Else lookup by normalizedName in suggested; if exactly one match use that key; if multiple error with candidates.
    """
    ident = identifier.strip()
    ident_lower = ident.lower()

    if "@" in ident:
        key = ident_lower
        doc = None
        for d in doctors:
            if (d.get("email") or "").strip().lower() == key:
                doc = d
                break
        if doc is None:
            for k, ent in history_doctors.items():
                if (ent.get("email") or "").strip().lower() == key:
                    key = k
                    break
        else:
            practitioner = (index.match(email=doc.get("email"), normalized_name=doc.get("normalizedName"), suggested_title=doc.get("title"))[0]) if index else None
            key = _doctor_key(doc, practitioner)
        return (key, doc)

    if ident_lower in history_doctors:
        entry = history_doctors[ident_lower]
        email = (entry.get("email") or "").strip().lower()
        norm = (entry.get("normalized_name") or "").strip().lower()
        doc = None
        for d in doctors:
            if email and (d.get("email") or "").strip().lower() == email:
                doc = d
                break
            if norm and (d.get("normalizedName") or "").strip().lower() == norm:
                doc = d
                break
        return (ident_lower, doc)

    matches = []
    for d in doctors:
        norm = (d.get("normalizedName") or "").strip().lower()
        if norm == ident_lower:
            matches.append(d)
    if not matches:
        from .suggested import resolve_doctor_fuzzy
        doc = resolve_doctor_fuzzy(doctors, identifier)
        if doc:
            matches = [doc]
    if not matches:
        raise ValueError(f"No doctor found for: {identifier}")
    if len(matches) > 1:
        candidates = [(m.get("email") or m.get("normalizedName") or "").strip() for m in matches]
        raise ValueError(f"Multiple doctors match '{identifier}'. Candidates: {candidates}")
    doc = matches[0]
    practitioner = None
    if index:
        practitioner = index.match(
            email=(doc.get("email") or "").strip() or None,
            normalized_name=(doc.get("normalizedName") or "").strip() or None,
            suggested_title=doc.get("title"),
        )[0]
    key = _doctor_key(doc, practitioner)
    return (key, doc)


def _days_since(iso_str: str | None) -> int | None:
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = now - dt
        return max(0, delta.days)
    except Exception:
        return None


def _case_themes(queries: list[str] | None) -> str:
    """Summarise query[] into 2-3 lines; include intent/insurance if present."""
    if not queries:
        return "No specific query themes available."
    text = " ".join(q.strip() for q in queries if q)
    if len(text) > 600:
        text = text[:597] + "..."
    return text.replace("\n", " ")


def cmd_draft(doctor_identifier: str, dry_run: bool, force: bool) -> int:
    """draft --doctor '<normalizedName or email>' [--dry-run] [--force]."""
    doctors = load_suggested_doctors()
    data = load_history()
    index = build_index()
    try:
        doctor_key, doc = resolve_doctor_key(doctor_identifier, doctors, data["doctors"], index)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    if doc is None:
        print(f"Doctor not in suggested list (key={doctor_key}); cannot generate draft.", file=sys.stderr)
        return 1

    if not force and is_docmap_network(doc):
        print(f"SKIPPED: {SKIP_DOCMAP_NETWORK} (doctor is part of DocMap network)")
        return 0

    email = (doc.get("email") or "").strip()
    norm_name = (doc.get("normalizedName") or "").strip()
    practitioner, matched_by, confidence, candidates_count = index.match(
        email=email or None,
        normalized_name=norm_name or None,
        suggested_title=doc.get("title"),
    )

    if not practitioner:
        practitioner = {
            "display_name": doc.get("name") or norm_name,
            "title": doc.get("title") or "",
            "last_name": "",
            "primary_specialty": doc.get("title") or "practitioner",
            "specialties": [],
            "clinical_interests": [],
            "areas_of_interest": [],
            "locations": [doc.get("location")] if doc.get("location") else [],
            "about": "",
            "profile_urls": [],
            "emails": [],
            "stable_id": None,
        }
        if doc.get("name"):
            parts = doc["name"].strip().split()
            if parts:
                practitioner["last_name"] = parts[-1]

    entry = get_doctor_entry(doctor_key)
    status = entry.get("status") or "active"
    last_sent_at = entry.get("last_sent_at")
    rec_count_at_send = entry.get("recommendation_count_at_send")
    current_tally = int(doc.get("whatsappTally") or 0)
    days_since = _days_since(last_sent_at)
    first_contact = last_sent_at is None

    # Draft gating: status first (before any LLM)
    if not force and status != "active":
        print(f"SKIPPED: {SKIP_STATUS_BLOCKED} (status={status})")
        return 0

    if not force:
        if last_sent_at and days_since is not None and days_since < config.COOLDOWN_DAYS:
            print(f"SKIPPED: {SKIP_COOLDOWN_ACTIVE}")
            return 0
        if last_sent_at is not None and rec_count_at_send is not None and current_tally <= rec_count_at_send:
            print(f"SKIPPED: {SKIP_NO_NEW_RECOMMENDATIONS}")
            return 0
        if first_contact and current_tally < 1:
            print(f"SKIPPED: {SKIP_NO_SIGNAL_FIRST_CONTACT}")
            return 0

    new_recos = (current_tally - rec_count_at_send) if (rec_count_at_send is not None) else None
    case_themes = _case_themes(doc.get("query"))
    previous_bodies = get_last_sent_bodies(doctor_key, 3)

    title = practitioner.get("title") or (doc.get("title") or "").strip()
    if not title and doc.get("name"):
        parts = doc["name"].strip().split()
        if parts:
            title = parts[0]
    last_name = practitioner.get("last_name") or ""
    if not last_name and doc.get("name"):
        parts = doc["name"].strip().split()
        if len(parts) >= 2:
            last_name = parts[-1]
    primary_specialty = practitioner.get("primary_specialty") or ""

    result = generate_draft(
        practitioner_profile=practitioner,
        total_recos_to_date=current_tally,
        new_recos_since_last_sent=new_recos,
        days_since_last_sent=days_since,
        case_themes=case_themes,
        previous_sent_bodies=previous_bodies,
        first_contact=first_contact,
        title=title,
        last_name=last_name,
        primary_specialty=primary_specialty,
        last_subject=entry.get("last_subject"),
    )

    match_note = f"matched_by={matched_by}, confidence={confidence}, candidates_count={candidates_count}"
    if hasattr(index, "keys_observed") and index.keys_observed:
        keys_preview = list(index.keys_observed)[:30]
        match_note += f"; keys_observed (sample): {keys_preview}"
    internal = result.get("internal_summary") or ""
    if internal:
        internal = internal.rstrip() + "\n" + match_note
    else:
        internal = match_note
    if not email:
        internal = "[EMAIL MISSING] " + internal

    print("Internal Summary:")
    print(internal)
    print()
    print("To:", email if email else "[EMAIL MISSING]")
    print("Subject:")
    print(result.get("subject", ""))
    print("Body:")
    print(result.get("body", ""))
    if result.get("suggested_next_step"):
        print("Suggested Next Step:")
        print(result.get("suggested_next_step", ""))

    if not dry_run:
        ensure_doctor_metadata(doctor_key, email=email or None, normalized_name=norm_name, primary_specialty=primary_specialty or None)
        # Create draft record in history first (plan)
        append_draft(
            doctor_key,
            result.get("subject", ""),
            result.get("body", ""),
            recos_at_draft_time=current_tally,
        )
        if config.GOOGLE_CREDENTIALS_PATH:
            try:
                from .gmail_client import create_draft, is_gmail_configured
                if is_gmail_configured():
                    gmail_result = create_draft(email or None, result.get("subject", ""), result.get("body", ""))
                    update_last_draft(
                        doctor_key,
                        gmail_draft_id=gmail_result.get("id"),
                        gmail_thread_id=gmail_result.get("thread_id"),
                    )
                    print("\nDraft created in Gmail (draft id: %s)" % gmail_result.get("id", ""))
            except Exception as e:
                update_last_draft(doctor_key, gmail_error=str(e))
                print("\nGmail draft failed: %s (draft saved in history)" % e, file=sys.stderr)

    return 0


def cmd_mark_sent(doctor_identifier: str, draft_index: int) -> int:
    """mark-sent --doctor '<doctor_key or email>' --draft-index <n>."""
    doctors = load_suggested_doctors()
    data = load_history()
    try:
        doctor_key, doc = resolve_doctor_key(doctor_identifier, doctors, data["doctors"], None)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    entry = get_doctor_entry(doctor_key)
    drafts = entry.get("drafts", [])
    if draft_index < 0 or draft_index >= len(drafts):
        print(f"Invalid --draft-index {draft_index} (have {len(drafts)} drafts)", file=sys.stderr)
        return 1
    draft = drafts[draft_index]
    current_tally = int(doc.get("whatsappTally", 0)) if doc else (draft.get("recos_at_draft_time") or 0)
    mark_sent(doctor_key, draft_index, draft.get("subject", ""), draft.get("body", ""), current_tally)
    print("Marked as sent. last_sent_at and recommendation_count_at_send updated.")
    return 0


def cmd_mark_converted(doctor_identifier: str, note: str | None) -> int:
    """mark-converted --doctor <key> [--note "..."]"""
    doctors = load_suggested_doctors()
    data = load_history()
    try:
        doctor_key, _ = resolve_doctor_key(doctor_identifier, doctors, data["doctors"], None)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    mark_converted(doctor_key, note)
    print("Marked as converted. status=converted, converted_at set." + (f" Note: {note}" if note else ""))
    return 0


def cmd_mark_dnc(doctor_identifier: str, note: str | None) -> int:
    """mark-dnc --doctor <key> [--note "..."]"""
    doctors = load_suggested_doctors()
    data = load_history()
    try:
        doctor_key, _ = resolve_doctor_key(doctor_identifier, doctors, data["doctors"], None)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    mark_dnc(doctor_key, note)
    print("Marked as do_not_contact. dnc_at set." + (f" Note: {note}" if note else ""))
    return 0


def cmd_inspect_practitioners() -> int:
    """inspect --practitioners."""
    from .practitioners import inspect_practitioners
    info = inspect_practitioners()
    if info.get("error"):
        print(info["error"], file=sys.stderr)
        return 1
    print("Path:", info.get("path"))
    print("Top-level type:", info.get("top_level_type"))
    print("Array path:", info.get("array_path"))
    print("Record count (sampled):", info.get("record_count"))
    print("Sample keys:", info.get("sample_keys"))
    print("Key frequency (top 50):", info.get("key_frequency"))
    return 0


def cmd_inspect_to_contact() -> int:
    """inspect --to-contact: list suggested doctors we write emails for (excluding DocMap network)."""
    doctors = load_suggested_doctors()
    to_contact = [d for d in doctors if not is_docmap_network(d)]
    docmap_count = len(doctors) - len(to_contact)
    print("Suggested doctors (from %s): %d total" % (config.SUGGESTED_DOCTORS_PATH, len(doctors)))
    print("DocMap network (excluded from outreach): %d" % docmap_count)
    print("To contact (we write emails for): %d" % len(to_contact))
    for d in to_contact:
        name = (d.get("normalizedName") or d.get("name") or "").strip()
        email = (d.get("email") or "").strip()
        tally = int(d.get("whatsappTally") or 0)
        print("  %s  %s  (tally=%d)" % (name or "(no name)", email or "[no email]", tally))
    return 0


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="outreach_agent")
    sub = parser.add_subparsers(dest="command", required=True)
    # draft
    p_draft = sub.add_parser("draft")
    p_draft.add_argument("--doctor", required=True, help="normalizedName or email")
    p_draft.add_argument("--dry-run", action="store_true")
    p_draft.add_argument("--force", action="store_true", help="Bypass cooldown / no-new-recos skip")
    # mark-sent
    p_sent = sub.add_parser("mark-sent")
    p_sent.add_argument("--doctor", required=True, help="doctor_key or email")
    p_sent.add_argument("--draft-index", type=int, required=True, help="Index of draft in drafts[] (0-based)")
    # mark-converted
    p_conv = sub.add_parser("mark-converted")
    p_conv.add_argument("--doctor", required=True, help="doctor_key or email")
    p_conv.add_argument("--note", default=None, help="Optional note")
    # mark-dnc
    p_dnc = sub.add_parser("mark-dnc")
    p_dnc.add_argument("--doctor", required=True, help="doctor_key or email")
    p_dnc.add_argument("--note", default=None, help="Optional dnc_note")
    # inspect
    p_inspect = sub.add_parser("inspect")
    p_inspect.add_argument("--practitioners", action="store_true", help="Show practitioners file info")
    p_inspect.add_argument("--to-contact", action="store_true", help="List suggested doctors we write emails for (excl. DocMap)")
    # sync
    p_sync = sub.add_parser("sync")
    args = parser.parse_args()

    if args.command == "draft":
        return cmd_draft(args.doctor, args.dry_run, args.force)
    if args.command == "mark-sent":
        return cmd_mark_sent(args.doctor, args.draft_index)
    if args.command == "mark-converted":
        return cmd_mark_converted(args.doctor, args.note)
    if args.command == "mark-dnc":
        return cmd_mark_dnc(args.doctor, args.note)
    if args.command == "sync":
        from .sync import cmd_sync
        return cmd_sync()
    if args.command == "inspect":
        if args.practitioners:
            return cmd_inspect_practitioners()
        if args.to_contact:
            return cmd_inspect_to_contact()
        print("Use --practitioners or --to-contact", file=sys.stderr)
        return 1
    return 0
