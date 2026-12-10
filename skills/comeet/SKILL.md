---
name: comeet
description: Read and update Upwind's Comeet recruiting system through the plugin's Comeet API tool — positions (list, details, salary range, internal requirements, create, update), openings (list, create), candidates (list, details, steps, interview outcomes, disposition, salary expectations, duplicates, create, update contact details), notes and conversations on a candidate profile, company questionnaires, and audit logs. Use whenever a task touches Comeet data — "who's in process for X", "open a new position", "add an opening", "add this candidate", "update the candidate's email", "add a note on", "log the email I sent", "who exported candidates", "check in Comeet", "בדקי בקומיט", "תפתחי משרה", "תוסיפי מועמד", "תוסיפי הערה", "מה הסטטוס של".
argument-hint: "<what to look up or change in Comeet>"
---

# Comeet

All Comeet work goes through one script:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/tools/comeet/comeet.py" <resource> <action> [options]
```

Below, `comeet` is short for that command. Run `comeet <resource> <action> --help` to see every flag. Output is JSON. Add `--pretty` if you need to read it yourself, but **summarize the result for the user** in a short table or bullets rather than pasting JSON.

## Ground rules (non-negotiable)

1. **Never delete or pseudonymize anything.** The tool has no command for it and blocks it in code. If someone asks, for example for a GDPR erasure, tell them it isn't supported here and must be done by a Comeet admin in the Comeet UI.
2. **Every change needs the user's explicit approval** before it is sent. Follow the write protocol below every time. One approval covers one write.
3. **Never print or echo `.env` contents or secrets.**
4. **Candidate data is personal data.** Don't save it in the repo. Put temporary JSON bodies in the session scratchpad, and only share results in the conversation where they were asked for.

## Reading (no approval needed)

| Need | Command |
|---|---|
| Check setup | `comeet whoami` |
| Open positions | `comeet positions list --status open` |
| Employee-only positions as well | `comeet positions list --employee-only` |
| Position details (salary range, hiring manager, lead recruiter, internal name, details, internal requirements) | `comeet positions get <uid> --include details,internal_requirements` |
| Recently changed positions | `comeet positions list --updated-after 2026-10-01` |
| Openings for a position | `comeet openings list --position <uid>` |
| Candidates in a position | `comeet candidates list --position <uid> --status "In progress"` |
| Recent pipeline activity | `comeet candidates list --updated-after 2026-10-01` |
| One candidate (steps, interviewers, future steps, outcome and recommendation, source, disposition, salary expectations) | `comeet candidates get <uid>` |
| Candidate by the ID in the Comeet UI URL | `comeet candidates get <id> --real-id` |
| Duplicate check | `comeet candidates duplicates --email x@y.com --first-name Dana --last-name Levi` |
| Questionnaires | `comeet questionnaires list` |
| Audit events (last 30 days only) | `comeet audit-logs list --after 2026-10-01 --event-types data_export,candidate` |
| Anything else (read-only) | `comeet get <path> key=value ...` |

Tips:
- **Resolve names to uids first.** Users say "the Senior Backend position" or "Dana Levi". List with filters, match the name, and if more than one matches, ask the user which one.
- **Keep pulls small.** Use filters and `--max-items` (default 200; `0` means all). Comeet enforces request limits, so avoid pulling everything when a filter will do.
- If the output shows `"truncated": true`, say so, and either narrow the filter or raise `--max-items`.
- Candidate statuses: `In progress`, `On hold`, `Awaiting Decision`, `Rejected`, `Withdrawn`, `Hired`. Step outcomes are `passed` or `failed`. Recommendations are `Strong Hire`, `Proceed`, `Not Sure` or `No Hire`.
- Which optional fields come back (salary, disposition, interviewers and so on) depends on the API key's permissions. If a field is missing, report it as "not returned". Don't treat a missing field as empty.
- Resume URLs expire after 15 minutes.

## Writing — mandatory protocol

| Change | Command |
|---|---|
| Create a position | `comeet positions create` |
| Update a position | `comeet positions update <uid>` |
| Create an opening | `comeet openings create` |
| Create a candidate | `comeet candidates create` |
| Update a candidate's contact details | `comeet candidates update <uid>` |
| Add a note to a candidate | `comeet notes create --candidate <uid>` |
| Log a conversation | `comeet conversations create --candidate <uid>` |
| Add a message to a conversation | `comeet conversations add-message --conversation <uid>` |

Without `--confirm`, every write command is a **dry run**. It prints the exact request and exits with code 3, and **nothing is sent**.

For **every** change:

1. **Prepare.**
   - Resolve all uids with read commands.
   - Before creating a candidate, run `candidates duplicates`. If there's a match, show it to the user and ask before going on.
   - Use flags for simple fields. For bigger bodies, write a JSON file in the scratchpad and pass `--data <file>`.
2. **Dry run.** Run the command without `--confirm`.
3. **Ask for approval.**
   - Show the user a plain-language summary ("Create opening *Backend Engineer #3* on position *Senior Backend*, reason New, expected hire 2026-12-01") plus the exact body from the dry run.
   - Ask with AskUserQuestion, offering **Approve** / **Edit** / **Cancel**.
4. **Execute only on Approve.** Re-run the **identical** command with `--confirm` added.
   - If the user picked Edit, change the body and go back to step 2.
   - If they picked Cancel, stop and say that nothing was sent.
5. **Report.** Give the new or updated uid and what changed. If it failed, quote Comeet's error and explain it (see below).

Never add `--confirm` without an approval given in this conversation for that exact payload. If the user asks for several changes, show them all as one numbered list and get approval for the whole list. If any payload then changes, ask again.

### Write examples

**Position** (required: `name`, `status`, `is_discreet`, lead recruiter email, hiring manager email):
```bash
comeet positions create --name "Senior Backend Engineer" --status open --discreet false \
  --lead-recruiter recruiter@upwind.io --hiring-manager manager@upwind.io \
  --department "R&D" --employment-type "Full-time" --location-uid <loc_uid> \
  --salary-min 30000 --salary-max 40000 --currency ILS --period monthly
```
- `--allow-fallback` assigns the earliest Owner if an email doesn't match a Comeet user.
- Put `categories`, `details` and `openings` in a `--data` JSON file.
- Field names inside `categories` and `details` must match fields that already exist in Comeet. Copy them from `positions get <uid> --include details` on a similar position.

**Update a position** (send only the fields that change; `status` is not among the documented update fields):
```bash
comeet positions update <uid> --hiring-manager new.manager@upwind.io
```

**Opening** (reason is one of `New` / `Replacement hire` / `Temporary replacement`; the status is `Open`):
```bash
comeet openings create --position <uid> --name "Backend Engineer #3" --expected-hire 2026-12-01 --reason New
```

**Candidate** (required: position, first name, last name):
```bash
comeet candidates create --position <uid> --first-name Dana --last-name Levi \
  --email dana@example.com --linkedin https://linkedin.com/in/... --resume /path/cv.pdf \
  --note "Referred by Noa (R&D)"
```

**Update contact details** (`updated_by` is filled in automatically):
```bash
comeet candidates update <uid> --email new@example.com --phone "+972..."
```

**Note** (HTML allowed: `<b>`, `<i>`, `<u>` only). Pass `--author-name` / `--author-email` set to the person you're working with, so the note is attributed to them:
```bash
comeet notes create --candidate <uid> --text "Phone screen: strong on Go, wants hybrid." \
  --author-name "Merav Tabib" --author-email merav.tabib@upwind.io
```

**Conversation** (records a message that was already sent elsewhere; it does not send email):
```bash
comeet conversations create --candidate <uid> --type email --visibility Recruiters \
  --subject "Next steps" --body "Hi Dana, ..." \
  --from-name "Merav Tabib" --from-email merav.tabib@upwind.io \
  --to-name "Dana Levi" --to-email dana@example.com
```
Visibility is one of `All` / `Managers/Recruiters` / `Recruiters`. Default to `Recruiters` unless the user says otherwise.

## Errors

| Error | Meaning / what to do |
|---|---|
| `Missing Comeet credentials` | `.env` is missing or empty. Run `comeet setup` to see what's missing. If the user has a filled-in env file, install it with `comeet setup --from <path>`. Otherwise tell them to copy `.env.example`, fill in `COMEET_API_KEY` and `COMEET_SECRET`, and give you its path. |
| HTTP 401 | The key or secret is wrong or expired. Check `.env`. |
| `no_permission` (403) | The key lacks that permission. Permission changes only take effect after a Comeet admin **revokes and re-enables** the integration. |
| `not_found` / `candidate_not_found` (404) | Wrong uid. Look it up again. For an ID copied from the UI, use `--real-id`. |
| `duplicate_candidate` / `candidate_post_conflict` (409) | The candidate already exists. Show the existing `candidate_uid` and ask the user what to do. |
| `Blocked: ...` | The tool refused a delete or pseudonymize request. This is by design. |
| Exit code 3 | A dry run. Expected before approval. |
