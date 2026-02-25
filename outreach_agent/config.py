"""Configuration from environment with defaults."""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Default paths (plan: default to whatsapp-suggested-doctors and integrated_practitioners paths)
_DEFAULT_SUGGESTED = (
    r"D:\Coding\Ranking algo optimisation\Local Doctor Ranking\recommendation-loop\output\whatsapp-suggested-doctors.json"
)
_DEFAULT_PRACTITIONERS = (
    r"D:\Coding\Ranking algo optimisation\Local Doctor Ranking\integrated_practitioners_with_isrctn_latest.json"
)

SUGGESTED_DOCTORS_PATH = os.getenv("SUGGESTED_DOCTORS_PATH", _DEFAULT_SUGGESTED)
PRACTITIONERS_PATH = os.getenv("PRACTITIONERS_PATH", _DEFAULT_PRACTITIONERS)
HISTORY_PATH = os.getenv("HISTORY_PATH", "data/email_history.json")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
MODEL = os.getenv("MODEL", "gpt-4.1")
FUZZY_THRESHOLD = int(os.getenv("FUZZY_THRESHOLD", "92"))
COOLDOWN_DAYS = int(os.getenv("COOLDOWN_DAYS", "10"))

MEETING_LINK = os.getenv(
    "MEETING_LINK",
    "https://meetings-eu1.hubspot.com/jack-ye/meet",
)

# Subject line: specific topic when we're focused (e.g. complex endometriosis)
SUBJECT_TOPIC = os.getenv("SUBJECT_TOPIC", "complex endometriosis").strip()

# Gmail (optional)
GOOGLE_CREDENTIALS_PATH = os.getenv("GOOGLE_CREDENTIALS_PATH", "")
GOOGLE_TOKEN_PATH = os.getenv("GOOGLE_TOKEN_PATH", "")

# Resolve HISTORY_PATH relative to project root if relative
if not os.path.isabs(HISTORY_PATH):
    _root = Path(__file__).resolve().parent.parent
    HISTORY_PATH = str(_root / HISTORY_PATH)
