---
name: pipeline-review
description: Review Upwind's recruiting pipeline from Comeet — open positions, candidates per stage, stuck candidates, time-in-stage and offers out — and produce a short status summary for the People team or hiring managers. Use for "pipeline review", "recruiting status", "where are we on hiring", "סטטוס גיוס", "מה קורה בגיוס", or weekly hiring syncs.
argument-hint: "[department, position or hiring manager]"
---

# Pipeline review

Build a recruiting status summary from live Comeet data. You can scope it to a department, a position or a hiring manager given in `$ARGUMENTS`. Read the data with the plugin's Comeet tool (see the `comeet` skill). This report is read-only.

## Steps

1. Get the open positions with `comeet positions list --status open`. Narrow them to the requested scope.
2. For each open position, get its active candidates with `comeet candidates list --position <uid> --status "In progress,On hold,Awaiting Decision"`. Count them by current step (`current_steps[].name`).
3. Flag:
   - **Stuck**: an active candidate with no update for more than 14 days.
   - **Thin funnel**: an open position with fewer than 3 active candidates.
   - **Late stage**: candidates at the offer or final-interview steps.
4. Produce the report:

```
## Recruiting pipeline — <scope> — <date>
**Open positions:** N · **Active candidates:** N · **Offers out:** N

| Position | Dept | Hiring mgr | Active | Late stage | Stuck | Days open |
|---|---|---|---|---|---|---|

### Needs attention
- <position> — <why> — <suggested next step>
```

5. Ask the user whether to share the report (Slack DM, channel or doc) before sending it anywhere.

## Notes

- Use the step names from Comeet exactly as they appear. Don't rename them.
- For the Hiring Pulse dashboard, use the `hiring-pulse` skill instead.
