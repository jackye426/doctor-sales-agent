"""Gmail API: OAuth2, create_draft. To left blank when to_email is None."""

from __future__ import annotations

import base64
import html
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from . import config


def _get_credentials():
    """Load OAuth2 credentials and token; return creds for building service."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    creds_path = config.GOOGLE_CREDENTIALS_PATH
    token_path = config.GOOGLE_TOKEN_PATH or (Path(creds_path).parent / "token.json" if creds_path else "")
    if not creds_path or not Path(creds_path).exists():
        return None

    scopes = [
        "https://www.googleapis.com/auth/gmail.compose",
        "https://www.googleapis.com/auth/gmail.readonly",
    ]
    creds = None
    if token_path and Path(token_path).exists():
        try:
            creds = Credentials.from_authorized_user_file(token_path, scopes)
        except Exception:
            pass
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(creds_path, scopes)
            creds = flow.run_local_server(port=0)
        if token_path:
            Path(token_path).parent.mkdir(parents=True, exist_ok=True)
            with open(token_path, "w") as f:
                f.write(creds.to_json())
    return creds


def get_gmail_service():
    """Build Gmail API service or return None if not configured."""
    creds = _get_credentials()
    if not creds:
        return None
    from googleapiclient.discovery import build
    return build("gmail", "v1", credentials=creds)


def _body_to_html_with_clickable_link(plain_body: str) -> str:
    """Convert plain body to HTML with the meeting link as a clickable <a> tag."""
    link_plain = f"You can book a time here: {config.MEETING_LINK}"
    link_html = f'You can book a time here: <a href="{html.escape(config.MEETING_LINK)}">{html.escape(config.MEETING_LINK)}</a>'
    if link_plain in plain_body:
        before, after = plain_body.split(link_plain, 1)
        html_before = html.escape(before).replace("\n", "<br>\n")
        html_after = html.escape(after).replace("\n", "<br>\n")
        return html_before + link_html + html_after
    return html.escape(plain_body).replace("\n", "<br>\n")


def create_draft(to_email: str | None, subject: str, body: str) -> dict[str, Any]:
    """
    Create a Gmail draft. If to_email is None, leave To header blank.
    Sends multipart (plain + HTML) so the meeting link appears clickable in clients.
    Returns draft resource with id, message.id, message.threadId; or raises.
    """
    service = get_gmail_service()
    if not service:
        raise ValueError("Gmail not configured: set GOOGLE_CREDENTIALS_PATH (and optionally GOOGLE_TOKEN_PATH)")

    message = EmailMessage()
    message.set_content(body)
    html_body = _body_to_html_with_clickable_link(body)
    message.add_alternative(html_body, subtype="html")
    if to_email and to_email.strip():
        message["To"] = to_email.strip()
    message["Subject"] = subject

    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
    draft_body = {"message": {"raw": raw}}
    draft = service.users().drafts().create(userId="me", body=draft_body).execute()

    result = {"id": draft.get("id")}
    if draft.get("message"):
        result["message_id"] = draft["message"].get("id")
        result["thread_id"] = draft["message"].get("threadId")
    return result


def is_gmail_configured() -> bool:
    """True if credentials path is set and file exists."""
    path = config.GOOGLE_CREDENTIALS_PATH
    return bool(path and Path(path).exists())
