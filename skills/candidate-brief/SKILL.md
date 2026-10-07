---
name: candidate-brief
description: Prepare a one-page brief on a candidate before an interview, debrief or offer discussion — their background, the position, where they are in the process, interviewer feedback so far, and open questions. Use for "brief me on candidate X", "prep me for the interview with", "debrief", "הכיני לי בריף על המועמד".
argument-hint: "<candidate name> [position]"
---

# Candidate brief

Read the data with the plugin's Comeet tool (see the `comeet` skill). This brief is read-only.

1. Find the candidate with `comeet candidates list --position <uid>`, or check by email or name with `comeet candidates duplicates`. Then pull the full record with `comeet candidates get <uid>`. It includes completed steps, interviewers, step outcomes and recommendations, and future steps.
2. Pull the position with `comeet positions get <uid> --include details` to get the role context: team, hiring manager, location and level.
3. Write the brief:

```
## <Candidate> — <Position>
**Stage:** <current step> · **In process since:** <date> · **Source:** <source>

**Background** — 3–4 bullets (current role, relevant experience, location)
**Feedback so far** — one line per completed step: interviewer, outcome, recommendation
**Open questions / risks** — what the next interviewer should probe
**Suggested focus for this conversation** — 2–3 bullets
```

4. Only write what the data shows. If feedback is missing, say "no feedback recorded". Never make up an assessment.
5. Leave out compensation expectations unless the person asking is on the People team.
