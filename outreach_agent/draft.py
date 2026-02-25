"""Draft orchestration: subject line logic, call LLM, return parsed output."""

from __future__ import annotations

from typing import Any

from . import config
from .prompt import build_user_prompt, parse_llm_output, SYSTEM_PROMPT


def _append_meeting_link(body: str) -> str:
    """Append meeting link line before 'Kind regards' so it is always present."""
    link_line = f"\nYou can book a time here: {config.MEETING_LINK}\n\n"
    if "Kind regards" in body:
        parts = body.split("Kind regards", 1)
        return parts[0].rstrip() + link_line + "Kind regards" + parts[1]
    return body.rstrip() + link_line + "Kind regards,\nJack Ye"


def _ensure_greeting(body: str, first_contact: bool) -> str:
    """Prepend a brief greeting for first contact if not already present."""
    if not first_contact:
        return body
    greeting = "I hope you are well."
    body_stripped = body.strip()
    if body_stripped.lower().startswith(greeting.lower()) or "hope you are well" in body_stripped[:80].lower():
        return body
    return greeting + "\n\n" + body_stripped


def build_subject(
    *,
    title: str,
    last_name: str,
    primary_specialty: str,
    total_recos: int,
    new_recos_since_last: int | None,
    first_contact: bool,
    days_since_last_sent: int | None,
    last_subject: str | None,
) -> str:
    """
    Subject line per plan: no region; use primary specialty and exact count.
    If first contact OR days_since_last_sent > 30: fresh subject.
    Else (<= 30 days): Re: previous_subject.
    """
    if not first_contact and days_since_last_sent is not None and days_since_last_sent <= 30 and last_subject:
        return f"Re: {last_subject}"
    # Use configured topic (e.g. "complex endometriosis") when set; else primary specialty
    topic = (config.SUBJECT_TOPIC or "").strip()
    if not topic:
        topic = (primary_specialty or "specialist enquiries").strip()
    N = (new_recos_since_last if new_recos_since_last is not None and not first_contact else total_recos)
    title_part = (title or "Dr").strip()
    last_part = (last_name or "").strip()
    if not last_part and first_contact:
        last_part = "there"
    return f"{title_part} {last_part}, {N} {topic} enquiries matched to you".strip()


def call_llm(user_message: str) -> str:
    """Call OpenAI with system + user message; return raw response content."""
    if not config.OPENAI_API_KEY:
        raise ValueError("OPENAI_API_KEY not set")
    from openai import OpenAI
    client = OpenAI(api_key=config.OPENAI_API_KEY)
    resp = client.chat.completions.create(
        model=config.MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ],
    )
    return (resp.choices[0].message.content or "").strip()


def generate_draft(
    *,
    practitioner_profile: dict[str, Any],
    total_recos_to_date: int,
    new_recos_since_last_sent: int | None,
    days_since_last_sent: int | None,
    case_themes: str,
    previous_sent_bodies: list[str],
    first_contact: bool,
    title: str,
    last_name: str,
    primary_specialty: str,
    last_subject: str | None,
) -> dict[str, Any]:
    """
    Build user prompt, call LLM, parse output. Then apply subject line logic and return
    { internal_summary, subject, body, suggested_next_step }.
    """
    user_msg = build_user_prompt(
        practitioner_profile=practitioner_profile,
        total_recos_to_date=total_recos_to_date,
        new_recos_since_last_sent=new_recos_since_last_sent,
        days_since_last_sent=days_since_last_sent,
        case_themes=case_themes,
        previous_sent_bodies=previous_sent_bodies,
        first_contact=first_contact,
    )
    raw = call_llm(user_msg)
    parsed = parse_llm_output(raw)
    subject = build_subject(
        title=title,
        last_name=last_name,
        primary_specialty=primary_specialty or "",
        total_recos=total_recos_to_date,
        new_recos_since_last=new_recos_since_last_sent,
        first_contact=first_contact,
        days_since_last_sent=days_since_last_sent,
        last_subject=last_subject,
    )
    parsed["subject"] = subject
    body = _append_meeting_link(parsed.get("body", ""))
    parsed["body"] = _ensure_greeting(body, first_contact)
    return parsed
