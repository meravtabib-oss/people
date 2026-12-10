# Upwind People — Claude plugin

The Claude plugin for Upwind's People (HR) team. It connects Claude to
**Comeet** (read and update, never delete) and adds Upwind-specific skills for
recruiting and managing people.

## What's inside

```
.claude-plugin/
  plugin.json          # plugin manifest
  marketplace.json     # lets the team install this repo as a marketplace
.env.example           # template for Comeet credentials (.env is git-ignored)
skills/                # Upwind HR skills (auto-discovered)
  comeet/              # read & update Comeet, with approval before every change
  pipeline-review/     # recruiting status summary from Comeet
  candidate-brief/     # one-page brief before an interview / debrief
  job-description/     # draft a JD in Upwind's voice for Comeet
  people-email-router/ # route CVs from the "People Email" position to the open position they fit
tools/                 # scripts behind the skills
  comeet/comeet.py     # Comeet API tool (stdlib Python, dry-run by default)
  comeet/cv_router.py  # People Email CV router helper (used by people-email-router)
skill-packages/        # standalone .skill builds (for claude.ai / ~/.claude/skills)
  comeet/              # SKILL.md + setup guide + env template; script copied in from tools/
  build.py             # python3 skill-packages/build.py  ->  dist/comeet.skill
```

### Standalone `comeet.skill`

For people who use claude.ai, or who don't install the plugin, run
`python3 skill-packages/build.py` to build `dist/comeet.skill` (git-ignored) and share that file.
It bundles `tools/comeet/comeet.py`, so rebuild it after you change the script. The setup guide
inside it, [skill-packages/comeet/references/setup.md](skill-packages/comeet/references/setup.md),
explains how to create and upload the `comeet.env` credentials file.

### Comeet support

| Area | Read | Change (only after your approval) |
|---|---|---|
| Positions | list (incl. employee-only), details, salary range, hiring manager / lead recruiter, internal name, internal requirements | create, update |
| Openings | list, details | create |
| Candidates | list, details, steps and interviewers, future steps, outcome and recommendation, source, disposition, salary expectations, duplicates | create, update contact details |
| Notes / Conversations | — | add a note, log a conversation or message |
| Questionnaires, Audit logs | list | — |

**Safety:**
- Every change is shown to you as a dry-run preview, and is sent only after you approve it.
- Deleting and pseudonymizing persons are blocked in code.
- See [tools/README.md](tools/README.md) for details.

## Setup

1. **Install the plugin** in Claude Code:

   ```
   /plugin marketplace add meravtabib-oss/people
   /plugin install upwind-people@upwind-people
   ```

   For local development, run `claude --plugin-dir /path/to/people` instead.

2. **Add your Comeet credentials.** Ask a Comeet Admin/Owner for the **API key**.
   It's on Comeet's *Integrations* page. Get the **secret** from Comeet support.
   Then create the `.env` file from the template
   [`.env.example`](.env.example):

   ```bash
   mkdir -p ~/.comeet-tool
   cp .env.example ~/.comeet-tool/.env   # marketplace install
   # or: cp .env.example .env            # working from a clone of this repo
   # then edit the file and fill in COMEET_API_KEY and COMEET_SECRET
   ```

   The tool looks for `.env` in the repo root first, then in `~/.comeet-tool/.env`.
   `COMEET_ENV_FILE` can point at any other location. `.env` is git-ignored, so it
   is never committed.

3. **Check it works:** from the repo folder, run
   `python3 tools/comeet/comeet.py whoami`. Then ask Claude
   *"what positions are open in Comeet?"*

Requirements: `python3` 3.9+ (preinstalled on macOS). No other dependencies.

## Using it

| Ask Claude… | Skill |
|---|---|
| "Who's in process for the Senior Backend position?" | `comeet` |
| "Add a note on Dana Levi: strong phone screen" / "תפתחי משרה חדשה" | `comeet` (asks before saving) |
| "Recruiting pipeline review for R&D" / "סטטוס גיוס" | `pipeline-review` |
| "Brief me on Dana Levi before tomorrow's interview" | `candidate-brief` |
| "Write a JD for a Product Designer, Tel Aviv" | `job-description` |
| "תעבירי את קורות החיים מ-People Email" / "what's waiting for review?" | `people-email-router` (moves clear matches on its own) |

You can also call a skill directly, for example `/upwind-people:pipeline-review R&D`.

## Contributing

- **New skill:** add `skills/<name>/SKILL.md` with `name` and `description` frontmatter.
  The description decides when Claude uses the skill, so list real trigger phrases
  (English and Hebrew).
- **New tool:** see [tools/README.md](tools/README.md).
- **Before pushing changes to the Comeet tool:** run `python3 tools/comeet/comeet.py selftest`
  and `python3 tools/comeet/cv_router_selftest.py`.
  It works offline and checks auth, the delete block and the dry-run step.
- **Data safety:** never commit candidate or employee data, exports or secrets (`.env`).
- Bump `version` in `.claude-plugin/plugin.json` when you ship changes.

## Roadmap

- Move the existing Upwind HR skills into this plugin: hiring-pulse, offboarding-docs,
  salary-cycle-letters, sales-offer-letters, pulsewind-monthly. Remove their personal data first.
- Add the People-knowledge agent (`agents/`) for policy questions.
