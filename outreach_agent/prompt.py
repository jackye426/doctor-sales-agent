"""Build prompts for draft email and parse LLM output (Internal Summary, Subject, Body, Next step)."""

from __future__ import annotations

import re
from typing import Any

SYSTEM_PROMPT = """You draft personalised onboarding outreach emails to doctors we have recommended to patients. Output only the structured blocks requested; no extra commentary.

Tone and constraints:
- Collegial, calm, concise, evidence-based. No hype, no marketing language, no mention of AI or automation.
- No emojis, no exclamation marks, no bullet points in the email body.
- Under 200 words for the email body. Use UK spelling.
- Do not reuse sentences or clauses from the "Avoid reusing phrasing from these" section. Vary sentence structures and framing. Do not repeat openings or boilerplate onboarding paragraphs verbatim.

Email must:
- For first contact only, start with a brief professional greeting (e.g. "I hope you are well.").
- Include total recommendations to date and (if follow-up) new recommendations since last contact.
- Explain why the doctor was chosen using their profile (specialty, clinical interests, affiliations).
- Explain why onboarding matters: so suitable patients can reach them directly and convert high-intent enquiries into booked consultations, instead of informal name suggestions.
- End the body with: "Would you be open to a short 15-minute introduction call?"
- Close with: "Kind regards,\nJack Ye"
"""


def build_user_prompt(
    *,
    practitioner_profile: dict[str, Any],
    total_recos_to_date: int,
    new_recos_since_last_sent: int | None,
    days_since_last_sent: int | None,
    case_themes: str,
    previous_sent_bodies: list[str],
    first_contact: bool,
) -> str:
    """Build the user message with profile, stats, case themes, and previous emails to avoid repeating."""
    lines = [
        "## Practitioner profile (use for fit rationale)",
        f"Display name: {practitioner_profile.get('display_name') or 'N/A'}",
        f"Title: {practitioner_profile.get('title') or 'N/A'}",
        f"Last name: {practitioner_profile.get('last_name') or 'N/A'}",
        f"Primary specialty (use this exact term in subject and body): {practitioner_profile.get('primary_specialty') or 'N/A'}",
    ]
    if practitioner_profile.get("specialties"):
        lines.append("Specialties: " + "; ".join(practitioner_profile["specialties"][:10]))
    if practitioner_profile.get("clinical_interests"):
        lines.append("Clinical interests: " + "; ".join(practitioner_profile["clinical_interests"][:8]))
    if practitioner_profile.get("areas_of_interest"):
        lines.append("Areas of interest: " + "; ".join(practitioner_profile["areas_of_interest"][:8]))
    if practitioner_profile.get("locations"):
        lines.append("Locations: " + "; ".join(practitioner_profile["locations"][:5]))
    if practitioner_profile.get("about"):
        lines.append("About: " + (practitioner_profile["about"][:500] or ""))
    lines.append("")
    lines.append("## Stats")
    lines.append(f"Total recommendations to date: {total_recos_to_date}")
    if new_recos_since_last_sent is not None and not first_contact:
        lines.append(f"New recommendations since last contact: {new_recos_since_last_sent}")
    if days_since_last_sent is not None and not first_contact:
        lines.append(f"Days since last email sent: {days_since_last_sent}")
    lines.append("")
    lines.append("## Anonymised case themes (patient enquiries we matched to this doctor)")
    lines.append(case_themes or "No specific query themes available.")
    if previous_sent_bodies:
        lines.append("")
        lines.append("## Avoid reusing phrasing from these (do not reuse sentences/clauses)")
        for i, body in enumerate(previous_sent_bodies, 1):
            lines.append(f"--- Previous email {i} ---")
            lines.append(body[:1500])
            lines.append("")
    lines.append("")
    lines.append("Output exactly four blocks in this order, each block starting with the label on its own line:")
    lines.append("INTERNAL SUMMARY:")
    lines.append("(max ~6 lines for our internal notes: match status, email missing?, key points)")
    lines.append("SUBJECT:")
    lines.append("(one line; use primary specialty and exact count; no region)")
    lines.append("BODY:")
    lines.append("(email body only, no bullets, under 200 words, UK spelling, ending with the 15-min call line and Kind regards, Jack Ye)")
    lines.append("SUGGESTED NEXT STEP:")
    lines.append("(optional one line)")
    return "\n".join(lines)


def parse_llm_output(text: str) -> dict[str, str]:
    """Parse LLM response into internal_summary, subject, body, suggested_next_step."""
    result = {
        "internal_summary": "",
        "subject": "",
        "body": "",
        "suggested_next_step": "",
    }
    # Case-insensitive block headers
    pattern = re.compile(
        r"INTERNAL\s+SUMMARY:\s*(.*?)(?=SUBJECT:|\Z)",
        re.DOTALL | re.IGNORECASE,
    )
    m = pattern.search(text)
    if m:
        result["internal_summary"] = m.group(1).strip()

    pattern = re.compile(
        r"SUBJECT:\s*(.*?)(?=BODY:|\Z)",
        re.DOTALL | re.IGNORECASE,
    )
    m = pattern.search(text)
    if m:
        result["subject"] = m.group(1).strip().split("\n")[0].strip()

    pattern = re.compile(
        r"BODY:\s*(.*?)(?=SUGGESTED\s+NEXT\s+STEP:|\Z)",
        re.DOTALL | re.IGNORECASE,
    )
    m = pattern.search(text)
    if m:
        result["body"] = m.group(1).strip()

    pattern = re.compile(
        r"SUGGESTED\s+NEXT\s+STEP:\s*(.*?)\Z",
        re.DOTALL | re.IGNORECASE,
    )
    m = pattern.search(text)
    if m:
        result["suggested_next_step"] = m.group(1).strip().split("\n")[0].strip()

    return result
