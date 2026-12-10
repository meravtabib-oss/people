---
name: people-email-router
description: Route the CVs that arrive at the "People Email" position in Comeet to the open position each one fits, based on the CV and on each position's description and requirements. Clear matches are moved automatically (the candidate is created in the target position with the CV and a note that explains why); unclear ones are held for Merav's decision. Runs 3 times a day as a scheduled task, and on request. Use whenever someone asks to sort, route, move or check the CVs in People Email, asks what the router did, or approves a held candidate — "תעבירי את קורות החיים מ-People Email", "תמייני את קורות החיים", "מה הגיע לפיפל אימייל", "מה הראוטר העביר", "מה מחכה לאישור שלי", "תעבירי את X למשרה Y", "route the People Email CVs", "sort the inbox CVs", "what's waiting for review".
argument-hint: "[run | queue | history | route <candidate> to <position>]"
---

# People Email CV router

CVs emailed to the **People Email** position in Comeet (its apply address forwards there) arrive as
candidates in that position. This skill reads each new CV, finds the open position it fits, and moves it.

All work goes through the router script:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/tools/comeet/cv_router.py" <command> [options]
```

Below, `router` is short for that command (from a clone of the repo, `${CLAUDE_PLUGIN_ROOT}` is the repo
root). It uses the same credentials as the comeet skill's `comeet.py`. Output is JSON: summarize it,
never paste it.

## How a "move" works

The Comeet API has no "move to another position" call. A move is:

1. the candidate is **created in the target position** with the same contact details and CV, plus a note:
   why this position, which other positions were considered, and the original source;
2. a **note is added on the candidate in People Email**: "Moved to X (new candidate …). Close this candidate in People Email.";
3. the candidate is remembered locally (`~/.comeet-tool/cv-router/state.json`, uids and reasons only), so it is never processed twice.

The API cannot close or reject the candidate in People Email. The recruiting team closes it in the Comeet UI.

## Authorization (decided by Merav, 2026-12-09)

- **High-confidence match → move automatically, without asking.** This is a standing approval for this
  skill only, and only for `route --confirm` on a match that meets every test in "High confidence" below.
  It is the one exception to the comeet skill's rule that every write needs approval.
- **Anything less → do not write to Comeet.** Hold it (`hold --status review`) with the suggested positions,
  and report it to Merav. It moves only after she approves it in a conversation.
- **One target position per CV**: the best fit only. Other good fits go in `--considered`.
- Never reject, withdraw, delete or close a candidate. Never route to People Email itself.

## The run (scheduled or "תריצי את הראוטר")

1. **New CVs:** `router pending`. If `count` is 0, report "אין קורות חיים חדשים ב-People Email" and stop.
2. **Position index:** `router positions`. Compact list of every open position: uid, name, department,
   location, workplace type, hiring manager. Details are cached and only changed positions are fetched
   again. `details_missing: true` means Comeet hasn't returned that position's text yet; fetch it with
   `router position <uid>` when it's on a shortlist. Don't use `--refresh` unless asked (Comeet blocks bursts).
3. **For each candidate**, oldest first:
   1. `router fetch-cv <uid> --out <scratchpad>/cvs`. Read the file: PDF with the Read tool, Word through the
      `text_file` it returns. No CV → `router hold <uid> --status no-resume --reason "No CV attached"`, next.
   2. From the CV, note: target role family, years and level of experience, core skills, current location
      and where they can work, language skills, and student/graduate status.
   3. **Shortlist** 1–5 positions from the index by role family and location. Several positions often
      share a name (e.g. "Software Engineer", Tel Aviv, different teams and hiring managers); put all of them
      on the shortlist.
   4. `router position <uid> <uid> ...` and read the Description, Requirements and Internal requirements.
   5. **Decide** using the tests below.
   6. High confidence → route:
      ```bash
      router route <cand_uid> --position <pos_uid> \
        --reason "6 yrs backend in Go/K8s, based in Tel Aviv; meets the must-haves (Go, AWS, distributed systems)" \
        --considered "Backend Team Lead 4F.071: no management experience" --confirm
      ```
      Write `--reason` and `--considered` in English, about the CV vs. the requirements, 1–2 sentences each.
      If the output says `duplicate`, the person is already in that position; it was noted, nothing was created.
   7. Otherwise → hold:
      ```bash
      router hold <cand_uid> --status review --reason "Fits both Frontend TLV and Full Stack TLV equally" --suggest CA.042,8F.570
      router hold <cand_uid> --status no-match --reason "Hardware engineer; no open hardware roles"
      ```
4. **Delete the downloaded CVs** from the scratchpad (`rm -r <scratchpad>/cvs`).
5. **Report** to Merav in Hebrew, short:
   - Moved: candidate → position, one-line reason.
   - Waiting for you (review): candidate, suggested positions and why it wasn't clear-cut.
   - No match / no CV: candidate and reason.
   - Anything that failed (quote the error).
   Use names here (the report stays in the conversation); the state file has no names.

## High confidence: every test must pass

1. **Role family** — the CV's recent experience is clearly in this position's function
   (e.g. backend engineering → a backend role, not "any engineering role").
2. **Location / work eligibility** — the candidate lives in, or states they can work in, the position's
   location or remote region. Tel Aviv roles need Israel; "US (Remote)" needs the US; and so on.
   If the CV doesn't say where they are, it's not high confidence.
3. **Level** — experience fits the level: no senior/lead role for a junior, no student or intern role for
   an experienced hire, and a student position needs a current student.
4. **Must-haves** — the CV shows most of the "Requirements" and "Internal requirements" that read as
   mandatory (years, core technology, language, domain). A position with no requirements text can't be a
   high-confidence target on its own name alone, unless the role and location are unambiguous.
5. **One clear winner** — the best position is clearly better than the next one. If two positions fit
   about equally (often same-name positions on different teams) and the requirements don't separate them,
   hold it for review with both suggested.

Use only job-related information. Never weigh age, gender, family status, religion, nationality or origin,
health, military-service details beyond the skills they gave, or a photo, and never mention them in a reason.

## Review queue and approvals (interactive)

- "מה מחכה לאישור שלי" → `router queue`, show a short table (name, suggested positions, why), with the
  Comeet link.
- "תעבירי את X למשרה Y" → resolve X in the queue and Y in `router positions`, run `route` **without**
  `--confirm` (dry run), show the summary, ask with AskUserQuestion (Approve / Edit / Cancel), and on
  Approve re-run the same command with `--confirm`. A held candidate needs `--force` only if it was
  already routed.
- "Leave it" / "not relevant" → `router hold <uid> --status no-match --reason "..."` so it stops showing up.
- "מה הראוטר עשה השבוע" → `router history --days 7`.

## Scheduled task

Runs as a local scheduled task, Sun–Thu at 09:00, 13:00 and 17:00 (Israel time), with the prompt:
"Run the people-email-router skill: route new CVs from the People Email position in Comeet. Move only
high-confidence matches; hold the rest for review. Report in Hebrew." The run is unattended, so it never
asks questions; anything unclear is held for review.

## Errors

| Error | What to do |
|---|---|
| `Comeet returned a web page instead of data` / HTTP 403 with an HTML page | Comeet's temporary block after too many requests. Stop, report it, and let the next run continue. The position cache keeps what was fetched. |
| `Expected one open position named 'People Email'` | The position was renamed or closed. Ask Merav, or set `CV_ROUTER_INBOX=<uid>`. |
| `is not open` | The target position closed. Pick again from `router positions`. |
| `already handled` | It was routed before. Use `--force` only if Merav asks to route it again. |
| `resume: null` from `fetch-cv` | No CV, or the API key lacks the resume permission. Hold as `no-resume`. |
| Anything else | See the Errors table in the comeet skill. |
