# Doctor onboarding email agent

Generates personalised onboarding outreach email drafts to doctors we recommend to patients. Copy/paste only; no automated sending.

## Setup

1. Python 3.10+
2. Install: `pip install -r requirements.txt`
3. Copy `.env.example` to `.env` and set at least `OPENAI_API_KEY`. Optionally override paths and `MODEL`, `FUZZY_THRESHOLD`, `COOLDOWN_DAYS`.

## Commands

- **Draft** (generates email for you to copy/send):
  ```bash
  python -m outreach_agent draft --doctor "<normalizedName or email>" [--dry-run] [--force]
  ```
  Use `--dry-run` to print the draft without saving it to history. Use `--force` to bypass cooldown or no-new-recommendations skip.

- **Mark as sent** (after you have sent the email):
  ```bash
  python -m outreach_agent mark-sent --doctor "<doctor_key or email>" --draft-index <n>
  ```
  `--draft-index` is the 0-based index of the draft in that doctor's drafts list (0 = most recent).

- **Inspect practitioners dataset** (schema and key stats):
  ```bash
  python -m outreach_agent inspect --practitioners
  ```

## Inputs

- **Suggested doctors**: JSON path from `SUGGESTED_DOCTORS_PATH` (see `.env.example`).
- **Practitioners**: JSON path from `PRACTITIONERS_PATH`; stream-loaded, schema-adaptive.
- **History**: `data/email_history.json` (created automatically).

## How the WhatsApp suggested-doctors file is used

There is **no separate sync step**. This project does not copy or cache the WhatsApp file.

- **When**: Every time you run a command that needs the doctor list, the app **reads the file from disk** at that moment. So you always see the latest contents of whatever path is in `SUGGESTED_DOCTORS_PATH`.
- **Where**: Typically that path points to the **output of your recommendation-loop** (e.g. `.../recommendation-loop/output/whatsapp-suggested-doctors.json`). When the recommendation-loop runs and writes a new file, the next time you run `draft`, `sync`, or `inspect --to-contact`, the outreach agent uses that updated file.
- **Flow**: 1) Your pipeline produces/updates `whatsapp-suggested-doctors.json`. 2) You run this agent (draft, sync, inspect). 3) The agent loads that JSON and uses it (tally, email, `partOfDocMapNetwork`, etc.). No sync command is required; “sync” with the WhatsApp file just means “read the file when you need it.”

## Tracking recommendation counts and when to draft

**How we know “2 two weeks ago, now 4”**

- **Current count** comes from the **WhatsApp suggested-doctors file**: each doctor has `whatsappTally` (total patients we’ve recommended to them so far). We read that file whenever we run a command, so the “now” number is always up to date.
- **What we last told them** is stored in **history** (`data/email_history.json`) per doctor:
  - `recommendation_count_at_send` = the tally at the time we last *sent* an email (e.g. 2).
  - `last_sent_at` = when that email was sent.
- So “new since last contact” = current `whatsappTally` − `recommendation_count_at_send` (e.g. 4 − 2 = 2 new). The draft uses this for the subject/body (e.g. “4 complex endometriosis enquiries” with “2 new since we last wrote”).

When we **send** (via Gmail sync or `mark-sent`), we set `recommendation_count_at_send` from the draft’s `recos_at_draft_time`, so the next run still compares correctly.

**When we write a draft for a specific doctor**

A draft is created only if all of the following hold (unless you use `--force`):

1. **Status** = `active` (not converted, not do-not-contact).
2. **Not in DocMap network** (we don’t onboard them).
3. **Cooldown**: at least 10 days since `last_sent_at`, or we’ve never sent (first contact).
4. **New recommendations**:  
   - First contact: `whatsappTally >= 1`.  
   - Follow-up: current `whatsappTally` > `recommendation_count_at_send`.

**Who to draft right now**

Run **sync**; it prints **“Eligible to email now”** — those are doctors who pass the rules above. You can then run `draft --doctor "..."` for any of them. Optionally use **`inspect --to-contact`** to see the full list of doctors we write to (excluding DocMap), with their current tally.

## Behaviour

- Skips drafting when cooldown active (default 10 days since last sent) or no new recommendations since last contact, unless `--force`.
- If the doctor has no email, the draft is still generated; output shows `To: [EMAIL MISSING]` outside the body.
- Subject uses primary specialty from the practitioner dataset and exact count; follow-ups within 30 days use `Re: <previous subject>`.
