---
name: comeet
description: Read and update Upwind's Comeet recruiting system with the bundled Comeet API script — positions (list, details, salary range, internal requirements, create, update), openings (list, create), candidates (list, details, steps, interview outcomes, disposition, salary expectations, duplicates, create, update contact details), notes and conversations on a candidate profile, questionnaires and audit logs. Also sets up the Comeet connection from an uploaded .env file. Use whenever a task touches Comeet data or its setup — "who's in process for X", "open a new position", "add an opening", "add this candidate", "add a note on", "log the email I sent", "who exported candidates", "check in Comeet", "connect Comeet", "here is my .env", "בדקי בקומיט", "תפתחי משרה", "תוסיפי מועמד", "תוסיפי הערה", "מה הסטטוס של", "תחברי את קומיט".
compatibility: Needs python3 (3.9+, standard library only) and network access to api.comeet.co. On claude.ai, code execution must be on and api.comeet.co allowed for network egress.
---

# Comeet

All Comeet work goes through one bundled script, `scripts/comeet.py`, inside this skill's folder:

```bash
python3 <skill-dir>/scripts/comeet.py <resource> <action> [options]
```

`<skill-dir>` is the folder this SKILL.md was loaded from (for example `~/.claude/skills/comeet` in Claude Code, or the skills folder under `/mnt/skills/` on claude.ai). Below, `comeet` is short for that whole command. Run `comeet <resource> <action> --help` to see every flag. Output is JSON. Add `--pretty` if you need to read it yourself, but **summarize the result for the user** in a short table or bullets rather than pasting JSON.

## Step 0 — make sure the connection is set up

Run `comeet setup` once at the start of the conversation. It reports whether credentials were found and never prints their values.

- `"configured": true` → go on to the user's request.
- `"configured": false` and `uploaded_env_files` lists a file → the user has uploaded their env file. Install it with `comeet setup --from <that path>`. It copies only the Comeet keys to `~/.comeet-tool/.env` (private, mode 600) and checks the connection. Then continue.
- `"configured": false` and nothing uploaded → walk the user through setup. Read `references/setup.md` and give them the steps for their environment (claude.ai or Claude Code). Keep it short: what file to create, what to put in it, how to upload it. The template is `assets/comeet.env.example`.

Each claude.ai conversation starts in a fresh sandbox, so on claude.ai the env file has to be uploaded again in every new chat that uses Comeet. In Claude Code, `~/.comeet-tool/.env` stays, so setup is a one-time thing.

If `setup --from` reports `verified: false`, use the Errors table at the bottom to explain why. On claude.ai, a connection error such as `Could not reach the Comeet API` almost always means network egress to `api.comeet.co` isn't allowed yet. See `references/setup.md`.

## Ground rules (non-negotiable)

1. **Never delete or pseudonymize anything.** The script has no command for it and blocks it in code. If someone asks, for example for a GDPR erasure, tell them it isn't supported here and must be done by a Comeet admin in the Comeet UI.
2. **Every change needs the user's explicit approval** before it is sent. Follow the write protocol below every time. One approval covers one write.
3. **Never print, echo, quote or `cat` the env file or the key and secret**, even when the user uploaded it. Use `comeet setup` to check it. If the user pastes a key or secret into the chat, don't repeat it back. Suggest that they upload a file instead next time.
4. **Candidate data is personal data.** Don't save it anywhere permanent. Put temporary JSON bodies in a scratch or temp folder, and only share results in the conversation where they were asked for.

## Reading (no approval needed)

| Need | Command |
|---|---|
| Check setup | `comeet setup`, then `comeet whoami` |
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
   - Use flags for simple fields. For bigger bodies, write a JSON file in a temp folder and pass `--data <file>`.
2. **Dry run.** Run the command without `--confirm`.
3. **Ask for approval.**
   - Show the user a plain-language summary ("Create opening *Backend Engineer #3* on position *Senior Backend*, reason New, expected hire 2026-12-01") plus the exact body from the dry run.
   - Ask for **Approve** / **Edit** / **Cancel**. Use a question tool (such as AskUserQuestion) if you have one, otherwise ask in chat.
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
| `Missing Comeet credentials` | No env file found. Run `comeet setup` and follow Step 0. |
| `... has no value for: COMEET_SECRET` | The uploaded file is missing a value. Ask the user to fill it in and upload it again. |
| `... already exists with different values` | An env file is already installed. Ask the user whether to replace it, and on yes re-run with `--force`. |
| `Could not reach the Comeet API` | No network path to `api.comeet.co`. On claude.ai, allow the domain for code execution (see `references/setup.md`). |
| HTTP 401 | The key or secret is wrong or expired. Ask the user to check the env file and upload it again. |
| `no_permission` (403) | The key lacks that permission. Permission changes only take effect after a Comeet admin **revokes and re-enables** the integration. |
| `not_found` / `candidate_not_found` (404) | Wrong uid. Look it up again. For an ID copied from the UI, use `--real-id`. |
| `duplicate_candidate` / `candidate_post_conflict` (409) | The candidate already exists. Show the existing `candidate_uid` and ask the user what to do. |
| `Blocked: ...` | The script refused a delete or pseudonymize request. This is by design. |
| Exit code 3 | A dry run. Expected before approval. |
