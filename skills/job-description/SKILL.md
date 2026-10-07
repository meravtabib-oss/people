---
name: job-description
description: Draft or refresh an Upwind job description / position posting — title, about Upwind, the role, responsibilities, requirements and nice-to-haves — in Upwind's tone, ready to paste into Comeet. Use for "write a JD", "job description for", "open a new position posting", "כתבי תיאור משרה".
argument-hint: "<role title> [team, level, location]"
---

# Job description

1. Gather the inputs: title, team, level, location or hybrid policy, the hiring manager's must-haves, and what success looks like at 6 and 12 months. Ask for anything missing in one short message.
2. If a similar position exists in Comeet, read it with `comeet positions list` / `comeet positions get <uid> --include details` (see the `comeet` skill) and reuse its wording so postings stay consistent.
3. Draft the posting:
   - **About Upwind** — reuse the standard company paragraph from an existing Comeet posting. Don't write a new one.
   - **About the role** — 2–3 sentences on the mission of the role.
   - **What you'll do** — 5–7 bullets that start with verbs.
   - **What you'll bring** — 5–7 real requirements. Avoid inflated year counts.
   - **Nice to have** — up to 4 bullets.
4. Use inclusive language: no gendered terms and no "rockstar" or "ninja". Keep each requirement to something that is truly needed.
5. Output the draft in markdown. If the user wants it in Comeet, use the `comeet` skill to create or update the position, with the draft in `details` and the approval step applied.
