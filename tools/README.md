# tools/

Scripts behind the plugin's skills. They run on the system `python3` (3.9+),
use only the standard library, and need no install step.

| Tool | What it is | Used by |
|---|---|---|
| `comeet/comeet.py` | Comeet Recruiting API tool: positions, openings, candidates, notes, conversations, questionnaires, audit logs | `skills/comeet` (and the skills that build on it) |
| `comeet/cv_router.py` | People Email CV router: lists new CVs in the People Email position, indexes open positions, downloads CVs, and moves a candidate (create in target + notes) | `skills/people-email-router` |

## comeet.py

**Setup:** copy `.env.example` to `.env` in the repo root, or to `~/.comeet-tool/.env`
for marketplace installs. Then fill in `COMEET_API_KEY` and `COMEET_SECRET`.
`.env` is git-ignored. Variables already set in your shell take priority over the file,
and `COMEET_ENV_FILE` can point at a different file.

You can also run `python3 tools/comeet/comeet.py setup --from <file>`. It copies only the `COMEET_*`
keys to `~/.comeet-tool/.env` (mode 600) and checks the connection. `setup` with no arguments
shows the credential status without printing any values.

```bash
python3 tools/comeet/comeet.py whoami                       # check credentials
python3 tools/comeet/comeet.py selftest                     # offline checks, no network
python3 tools/comeet/comeet.py positions list --status open --pretty
python3 tools/comeet/comeet.py candidates list --position <uid> --status "In progress"
python3 tools/comeet/comeet.py candidates get <uid> --pretty
python3 tools/comeet/comeet.py audit-logs list --after 2026-10-01
python3 tools/comeet/comeet.py <resource> <action> --help   # every flag
```

**Writes are safe by default:**
- `positions create|update`, `openings create`, `candidates create|update`,
  `notes create` and `conversations create|add-message` only print the exact request
  (a dry run, exit code `3`). Nothing is sent until you add `--confirm`.
- Confirmed writes are logged, without personal data, to `~/.comeet-tool/actions.log`.
- **Nothing can be deleted.** DELETE requests and the Persons delete/pseudonymize
  endpoints are blocked in code, and there is no command for them.

**Exit codes:** `0` OK · `1` error · `3` dry run (confirmation required).

## Adding a tool

- Put each tool in its own folder (`tools/<name>/`) with a header docstring.
- Read secrets from `.env` or environment variables. Never commit keys, or employee or
  candidate data. `.gitignore` already blocks `.env`, `*.csv`, `*.xlsx`, `data/` and `exports/`.
- Call the tool from a skill with `python3 "${CLAUDE_PLUGIN_ROOT}/tools/<name>/<script>.py"`.

## cv_router.py

Helper for the `people-email-router` skill. Claude decides on the match; the script fetches data and
performs the move. Run `python3 tools/comeet/cv_router.py --help` for the commands.

- `route` is a dry run unless `--confirm` is given (exit code `3`), like `comeet.py`.
- A "move" creates the candidate in the target position (contact details, CV, note with the reason) and
  adds a note on the original candidate in People Email. It never closes, rejects or deletes anything.
- Local state lives in `~/.comeet-tool/cv-router/` (`CV_ROUTER_HOME` to override): `state.json` holds
  uids, statuses and reasons only, and `positions.json` caches the open positions' texts.
- Position details are fetched one every 2 s (`CV_ROUTER_FETCH_PAUSE`), at most 40 per run (`CV_ROUTER_MAX_FETCH`), and only when a position changed,
  because Comeet blocks bursts of requests.
- Offline tests: `python3 tools/comeet/cv_router_selftest.py`.
