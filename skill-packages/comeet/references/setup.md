# Comeet skill — setup guide

Use this guide to walk a user through connecting the skill to Comeet. Give them
only the part for their environment, one step at a time, and keep it short.

## What the user needs (one time)

1. **Comeet API key.** A Comeet Admin or Owner copies it from Comeet → *Settings → Integrations*.
2. **Comeet secret.** Comeet support issues it together with API access. At Upwind, ask the People team if you don't have it.
3. **Permissions.** The integration's permissions decide what the skill can read or change. A Comeet admin sets them. A permission change only takes effect after the admin **revokes and re-enables** the integration.

## Create the env file

Create a plain-text file named **`comeet.env`** with this content and fill in the two values
(the template is `assets/comeet.env.example`):

```
COMEET_API_KEY=paste-the-api-key-here
COMEET_SECRET=paste-the-secret-here

# Optional
# COMEET_ACTOR_NAME=Your Name
# COMEET_BASE_URL=https://api.comeet.co
```

- One `KEY=value` per line. No spaces around `=`. Quotes are optional.
- Naming it `comeet.env` rather than `.env` keeps it visible in Finder and in file pickers.
  macOS hides files whose names start with a dot. If you already have a `.env`, press
  **Cmd+Shift+.** in the file picker to show hidden files, or just rename it.
- Save it somewhere private, such as your Documents folder. **Never** commit it to git, post it
  in Slack, or put it in a shared drive.

## claude.ai (web or desktop app)

**One-time settings:**
1. **Upload the skill.** Settings → Capabilities → Skills → *Upload skill* → choose `comeet.skill`, then switch it on.
2. **Turn on code execution.** Settings → Capabilities → *Code execution and file creation*.
3. **Allow Comeet on the network.** In the same section, under network egress / allowed domains, add
   `api.comeet.co` (or allow all domains). On a Team or Enterprise plan, an org Owner may have to
   do this. Without it, setup ends with `Could not reach the Comeet API`.

**In every new chat that uses Comeet:**
1. Attach `comeet.env` to your first message (paperclip or drag and drop), for example:
   *"Here's my Comeet env file — what positions are open?"*
2. Claude runs `setup`, which finds the file, installs it privately for this chat and checks the connection.

Why every chat: each claude.ai conversation runs in its own fresh sandbox, so files from earlier chats aren't there.

Good to know: an attached file becomes part of that conversation, so the key is stored in the chat
history. Use your own account only, don't share chats that contain the file, and delete the chat
if you're concerned. If the key ever leaks, ask a Comeet admin to rotate it.

## Claude Code (terminal, desktop or IDE)

The credentials are saved once, on your computer, in `~/.comeet-tool/.env`.

1. **Install the skill:**
   ```bash
   mkdir -p ~/.claude/skills && unzip -o comeet.skill -d ~/.claude/skills/
   ```
   (Already using the Upwind People plugin? It includes this skill as `upwind-people:comeet`, so you can skip this step.)
2. **Install the env file**, either way:
   - Ask Claude: *"set up Comeet from ~/Documents/comeet.env"*. Claude runs
     `python3 ~/.claude/skills/comeet/scripts/comeet.py setup --from ~/Documents/comeet.env`.
   - Or do it yourself:
     ```bash
     python3 ~/.claude/skills/comeet/scripts/comeet.py setup --from ~/Documents/comeet.env
     ```
3. **Check it:** `python3 ~/.claude/skills/comeet/scripts/comeet.py whoami`

After that, delete the copy in Documents if you like. The installed copy in
`~/.comeet-tool/.env` is the one the skill uses.

## What `setup` does

| Command | Effect |
|---|---|
| `setup` | Shows whether credentials are found (`set` / `missing`, never the values), and lists uploaded env files if it isn't configured yet. |
| `setup --from <file>` | Copies **only** the `COMEET_*` keys to `~/.comeet-tool/.env` with private permissions (600), then runs a read-only connection check. |
| `setup --from <file> --force` | Replaces an existing env file that has different values. |
| `setup --from <file> --no-verify` | Saves without the connection check. |

Lookup order for credentials: shell environment variables → `COMEET_ENV_FILE` if set →
a `.env` with Comeet keys in the Upwind People plugin repo → `~/.comeet-tool/.env`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `has no value for: COMEET_SECRET` | The file is missing a value, or has a typo in the key name. Fix it and upload again. |
| `Could not reach the Comeet API` | Network egress: allow `api.comeet.co` (claude.ai), or check VPN/proxy (Claude Code). |
| HTTP 401 | Wrong or expired key or secret. Copy them again, with no extra spaces. |
| `no_permission` (403) | The integration lacks that permission. A Comeet admin enables it, then revokes and re-enables the integration. |
| Upload picker doesn't show `.env` | Rename the file to `comeet.env`, or press Cmd+Shift+. to show hidden files. |
