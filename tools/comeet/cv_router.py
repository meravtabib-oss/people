#!/usr/bin/env python3
"""People Email CV router: helper commands for the `people-email-router` skill.

CVs sent to the "People Email" position in Comeet land there as candidates.
This tool does the mechanical part of moving each one to the open position it
fits. Claude reads the CV and decides on the match; the tool fetches the data
and performs the move.

The Comeet API has no "move candidate" call, so a move means:
  1. create the candidate in the target position (same contact details + the CV),
     with a note that explains why it was routed there;
  2. add a note on the original candidate in People Email ("moved to X");
  3. remember the candidate locally so it is not processed again.
The original candidate stays open in People Email. The API cannot close it.

Commands (output is JSON):
  pending                      People Email candidates not handled yet
  positions [--refresh]        compact index of the open positions (cached)
  position <uid> [<uid> ...]   full description and requirements of positions
  fetch-cv <cand_uid> --out D  download a candidate's CV (doc/docx also -> .txt)
  route <cand_uid> --position <uid> --reason TEXT [--considered TEXT] [--confirm]
  hold <cand_uid> --status review|no-match|no-resume --reason TEXT [--suggest uids]
  queue                        candidates waiting for a decision (review)
  history [--days N]           what was routed or held recently

`route` is a dry run unless --confirm is given (exit code 3), like comeet.py.
Local state (uids, statuses and reasons only, no names or contact details):
~/.comeet-tool/cv-router/state.json. Override the folder with CV_ROUTER_HOME.
"""

import argparse
import base64
import html
import html.parser
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import comeet as C  # noqa: E402  (same folder)

INBOX_NAME = "People Email"
ROUTER_NAME = "People Email CV Router"
HOME = Path(os.environ.get("CV_ROUTER_HOME") or Path.home() / ".comeet-tool" / "cv-router")
STATE_FILE = HOME / "state.json"
POSITIONS_CACHE = HOME / "positions.json"
RESUME_HOSTS = (".amazonaws.com", ".comeet.co", ".comeet.com")
HOLD_STATUSES = ("review", "no-match", "no-resume")
REQ_EXCERPT = 300
FETCH_PAUSE = float(os.environ.get("CV_ROUTER_FETCH_PAUSE") or 2)  # seconds between position fetches
MAX_FETCH = int(os.environ.get("CV_ROUTER_MAX_FETCH") or 40)  # per run; the rest wait for the next run


# ---------------------------------------------------------------- small helpers

def out(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def load_state():
    state = load_json(STATE_FILE, {})
    state.setdefault("candidates", {})
    return state


def record(state, cand_uid, **fields):
    entry = state["candidates"].setdefault(cand_uid, {})
    entry.update({k: v for k, v in fields.items() if v is not None})
    entry["time"] = C.now_iso()
    save_json(STATE_FILE, state)
    return entry


class _TextExtractor(html.parser.HTMLParser):
    BREAKS = {"p", "br", "li", "div", "h1", "h2", "h3", "h4", "tr", "ul", "ol"}

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.BREAKS:
            self.parts.append("\n- " if tag == "li" else "\n")

    def handle_data(self, data):
        self.parts.append(data)


def html_to_text(value):
    if not value:
        return ""
    parser = _TextExtractor()
    parser.feed(html.unescape(str(value)))
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def client():
    return C.get_client()


def inbox_uid(state, cl):
    """Resolve the People Email position uid by name (override: --inbox / CV_ROUTER_INBOX)."""
    forced = os.environ.get("CV_ROUTER_INBOX")
    if forced:
        return forced
    if state.get("inbox_uid"):
        return state["inbox_uid"]
    found = [p for p in cl.list_all("positions", {"status": "open"}, None)["items"]
             if (p.get("name") or "").strip().lower() == INBOX_NAME.lower()]
    if len(found) != 1:
        raise C.ComeetError("Expected one open position named '{}', found {}. Set CV_ROUTER_INBOX to its uid."
                            .format(INBOX_NAME, len(found)))
    state["inbox_uid"] = found[0]["uid"]
    save_json(STATE_FILE, state)
    return state["inbox_uid"]


def details_map(position):
    return {(d.get("name") or "").strip(): html_to_text(d.get("value"))
            for d in (position.get("details") or [])}


def category(position, name):
    for c in position.get("categories") or []:
        if (c.get("name") or "").lower() == name.lower():
            return c.get("value")
    return None


def person(user):
    if not isinstance(user, dict):
        return None
    return " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x) or None


# ---------------------------------------------------------------- positions

def _basic_entry(p):
    loc = p.get("location") or {}
    return {"uid": p.get("uid"), "name": p.get("name"), "department": p.get("department"),
            "location": loc.get("name") if isinstance(loc, dict) else loc,
            "workplace": category(p, "Workplace type"), "details_missing": True}


def refresh_positions(cl, inbox, force=False):
    """Open positions with their details, cached in POSITIONS_CACHE.

    Only new or changed positions are fetched again, one request every
    FETCH_PAUSE seconds (Comeet blocks bursts of requests with HTTP 403).
    Progress is saved as it goes; if Comeet starts refusing, the rest keep
    their basic fields and `details_missing`, and the next run continues.
    """
    cache = load_json(POSITIONS_CACHE, {})
    listed = cl.list_all("positions", {"status": "open"}, None)["items"]
    fresh, blocked, fetched = {}, False, 0
    for p in listed:
        uid = p.get("uid")
        if not uid or uid == inbox or p.get("is_template") or p.get("is_talent_pool"):
            continue
        old = cache.get(uid)
        if old and not old.get("details_missing") and not force \
                and old.get("time_updated") == p.get("time_updated"):
            fresh[uid] = old
            continue
        if blocked or (MAX_FETCH and fetched >= MAX_FETCH):
            fresh[uid] = old if old and not old.get("details_missing") else _basic_entry(p)
            continue
        if fetched:
            time.sleep(FETCH_PAUSE)
        fetched += 1
        try:
            full = cl.request("GET", "positions/{}".format(uid), {"include": "details"})
        except C.ComeetError as e:
            blocked = getattr(e, "status", None) in (403, 429)
            fresh[uid] = old if old and not old.get("details_missing") else _basic_entry(p)
            continue
        d = details_map(full)
        loc = full.get("location") or {}
        users = full.get("users") or {}
        fresh[uid] = {
            "uid": uid,
            "name": full.get("name"),
            "internal_name": full.get("internal_name"),
            "department": full.get("department"),
            "location": loc.get("name") if isinstance(loc, dict) else loc,
            "country": loc.get("country") if isinstance(loc, dict) else None,
            "workplace": category(full, "Workplace type"),
            "employment_type": full.get("employment_type"),
            "experience_level": full.get("experience_level"),
            "hiring_manager": person(users.get("hiring_manager")),
            "lead_recruiter": person(users.get("lead_recruiter")),
            "description": d.get("Description", ""),
            "requirements": d.get("Requirements", ""),
            "internal_requirements": d.get("Internal requirements", ""),
            "time_updated": p.get("time_updated"),
        }
        if fetched % 10 == 0:
            save_json(POSITIONS_CACHE, dict(cache, **fresh))
    save_json(POSITIONS_CACHE, fresh)
    return fresh


def cmd_positions(a):
    state = load_state()
    cl = client()
    positions = refresh_positions(cl, inbox_uid(state, cl), a.refresh)
    rows = []
    for p in sorted(positions.values(), key=lambda x: ((x.get("department") or "~"), x.get("name") or "")):
        row = {k: p.get(k) for k in ("uid", "name", "department", "location", "workplace",
                                       "experience_level", "hiring_manager") if p.get(k)}
        if p.get("internal_name") and p["internal_name"] != p.get("name"):
            row["internal_name"] = p["internal_name"]
        if a.with_requirements:
            req = p.get("requirements") or p.get("description") or ""
            row["requirements_excerpt"] = req[:REQ_EXCERPT]
        if p.get("details_missing"):
            row["details_missing"] = True
        elif not (p.get("requirements") or p.get("internal_requirements")):
            row["no_requirements"] = True
        rows.append(row)
    out({"count": len(rows), "positions": rows})


def cmd_position(a):
    state = load_state()
    cl = client()
    positions = load_json(POSITIONS_CACHE, {}) or refresh_positions(cl, inbox_uid(state, cl))
    result = []
    for uid in a.uids:
        p = positions.get(uid)
        if not p or p.get("details_missing"):
            full = cl.request("GET", "positions/{}".format(uid), {"include": "details"})
            d = details_map(full)
            p = {"uid": uid, "name": full.get("name"), "status": full.get("status"),
                 "description": d.get("Description", ""), "requirements": d.get("Requirements", ""),
                 "internal_requirements": d.get("Internal requirements", "")}
        result.append({k: v for k, v in p.items() if k != "time_updated"})
    out(result)


# ---------------------------------------------------------------- candidates

def get_candidate(cl, uid):
    cand = cl.request("GET", "candidates/{}".format(uid))
    if cand.get("deleted"):
        raise C.ComeetError("Candidate {} was deleted in Comeet.".format(uid))
    return cand


def cmd_pending(a):
    state = load_state()
    cl = client()
    inbox = inbox_uid(state, cl)
    params = {"status": "In progress"}
    if a.since:
        params["time_created:after"] = C.iso(a.since)
    items = cl.list_all("positions/{}/candidates".format(inbox), params, None)["items"]
    redo = {"error"} | ({"review"} if a.include_review else set())
    rows = []
    for c in items:
        uid = c.get("uid")
        if not uid or c.get("deleted"):
            continue
        seen = state["candidates"].get(uid)
        if seen and seen.get("status") not in redo:
            continue
        src = c.get("source") or {}
        resume = c.get("resume") or {}
        rows.append({
            "uid": uid,
            "name": " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x),
            "email": c.get("email"),
            "linkedin_url": c.get("linkedin_url"),
            "source": src.get("name") if isinstance(src, dict) else src,
            "time_created": c.get("time_created"),
            "resume_file": resume.get("name") if isinstance(resume, dict) else None,
            "previous_status": seen.get("status") if seen else None,
        })
    rows.sort(key=lambda r: r.get("time_created") or "")
    out({"inbox_position_uid": inbox, "count": len(rows), "candidates": rows})


def resume_bytes(cand):
    resume = cand.get("resume") or {}
    url = resume.get("url") if isinstance(resume, dict) else None
    if not url:
        return None, None
    host = urllib.parse.urlparse(url).netloc.lower()
    if urllib.parse.urlparse(url).scheme != "https" or not host.endswith(RESUME_HOSTS):
        raise C.ComeetError("Refusing to download a CV from an unexpected host: {}".format(host))
    with urllib.request.urlopen(url, timeout=60) as resp:
        data = resp.read()
    name = Path(resume.get("name") or "cv.pdf").name
    return name, data


def cmd_fetch_cv(a):
    cand = get_candidate(client(), a.uid)
    name, data = resume_bytes(cand)
    if data is None:
        out({"uid": a.uid, "resume": None, "note": "No CV attached (or the API key cannot see resumes)."})
        return C.EXIT_OK
    outdir = Path(a.out).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)
    ext = (Path(name).suffix or ".pdf").lower()
    path = outdir / "{}{}".format(a.uid.replace("/", "_"), ext)
    path.write_bytes(data)
    result = {"uid": a.uid, "file": str(path), "format": ext.lstrip(".")}
    if ext in (".doc", ".docx", ".rtf", ".odt", ".txt"):
        txt = path.with_suffix(".txt") if ext != ".txt" else path
        if ext != ".txt":
            subprocess.run(["textutil", "-convert", "txt", "-output", str(txt), str(path)],
                           check=False, capture_output=True)
        if txt.exists():
            result["text_file"] = str(txt)
    out(result)


def find_in_position(cl, cand, position_uid):
    """Existing candidate for the same person in the target position, if any."""
    params = {k: cand.get(k) for k in ("first_name", "last_name", "email", "linkedin_url") if cand.get(k)}
    if cand.get("mobile_phone") or cand.get("phone"):
        params["phone_number"] = cand.get("mobile_phone") or cand.get("phone")
    found = cl.request("GET", "sourcing/candidates/find_duplicates", params)
    found = found if isinstance(found, list) else C._extract_list(found)
    for f in found:
        if str(f.get("position_uid")) == str(position_uid):
            return f
    return None


def note_body(text):
    return {"text": text, "time_created": C.now_iso(),
            "created_by": {"type": "app", "first_name": ROUTER_NAME}}


def cmd_route(a):
    state = load_state()
    cl = client()
    inbox = inbox_uid(state, cl)
    seen = state["candidates"].get(a.uid)
    if seen and seen.get("status") in ("routed", "duplicate") and not a.force:
        raise C.ComeetError("Candidate {} was already handled ({} -> {}). Use --force to route again."
                            .format(a.uid, seen.get("status"), seen.get("position_name")))
    if a.position == inbox:
        raise C.ComeetError("The target position is the People Email inbox itself.")

    target = cl.request("GET", "positions/{}".format(a.position))
    if (target.get("status") or "").lower() != "open":
        raise C.ComeetError("Position {} ({}) is not open.".format(a.position, target.get("name")))
    tname = target.get("name")
    cand = get_candidate(cl, a.uid)
    if str(cand.get("position_uid")) != str(inbox):
        raise C.ComeetError("Candidate {} is not in the People Email position.".format(a.uid))

    existing = find_in_position(cl, cand, a.position)
    if existing:
        msg = "Already a candidate in '{}' ({}). Nothing created.".format(tname, existing.get("uid"))
        if a.confirm:
            cl.request("POST", "candidates/{}/notes".format(a.uid), body=note_body(
                "Already in process for <b>{}</b> (candidate {}). Close this one in People Email.".format(
                    html.escape(tname), existing.get("uid"))))
            record(state, a.uid, status="duplicate", position_uid=a.position, position_name=tname,
                   new_candidate_uid=existing.get("uid"), reason=a.reason)
        out({"duplicate": True, "message": msg, "dry_run": not a.confirm})
        return C.EXIT_OK if a.confirm else C.EXIT_CONFIRM_REQUIRED

    name, data = resume_bytes(cand)
    body = {"position_uid": a.position}
    for k in ("first_name", "middle_name", "last_name", "email", "phone", "mobile_phone", "linkedin_url"):
        if cand.get(k):
            body[k] = cand[k]
    if data is not None:
        body["resume"] = {"name": name, "file": base64.b64encode(data).decode("ascii")}
    src = cand.get("source") or {}
    src_name = src.get("name") if isinstance(src, dict) else src
    lines = ["Routed automatically from the <b>People Email</b> inbox (candidate {}).".format(a.uid),
             "<b>Why this position:</b> {}".format(html.escape(a.reason))]
    if a.considered:
        lines.append("<b>Also considered:</b> {}".format(html.escape(a.considered)))
    if src_name:
        lines.append("Original source: {}".format(html.escape(str(src_name))))
    body["note"] = "<br>".join(lines)
    C.require(body, "position_uid", "first_name", "last_name")

    if not a.confirm:
        out({"dry_run": True, "target": {"uid": a.position, "name": tname},
             "create_candidate": C.redact_for_preview(body),
             "note_on_people_email_candidate": "Moved to '{}' ...".format(tname)})
        print("\nDRY RUN - nothing was sent. Re-run with --confirm to move the candidate.", file=sys.stderr)
        return C.EXIT_CONFIRM_REQUIRED

    C.check_allowed("POST", "candidates")
    try:
        created = cl.request("POST", "candidates", body=body)
    except C.ComeetError as e:
        record(state, a.uid, status="error", position_uid=a.position, position_name=tname, error=str(e)[:300])
        raise
    new_uid = created.get("uid") if isinstance(created, dict) else None
    C.log_action("POST", "candidates", created)
    entry = record(state, a.uid, status="routed", position_uid=a.position, position_name=tname,
                   new_candidate_uid=new_uid, reason=a.reason, considered=a.considered)
    if entry.pop("error", None) is not None:
        save_json(STATE_FILE, state)
    try:
        cl.request("POST", "candidates/{}/notes".format(a.uid), body=note_body(
            "Moved to <b>{}</b> (new candidate {}) by the CV router. Close this candidate in People Email."
            .format(html.escape(tname), new_uid)))
        C.log_action("POST", "candidates/{}/notes".format(a.uid), {})
    except C.ComeetError as e:
        record(state, a.uid, note_error=str(e)[:300])
    out({"routed": True, "people_email_candidate": a.uid, "new_candidate_uid": new_uid,
         "position": {"uid": a.position, "name": tname}})
    return C.EXIT_OK


def cmd_hold(a):
    state = load_state()
    record(state, a.uid, status=a.status, reason=a.reason,
           suggested=C.csv_list(a.suggest) if a.suggest else None)
    out({"held": a.uid, "status": a.status})


def cmd_queue(a):
    state = load_state()
    cl = client()
    rows = []
    for uid, e in state["candidates"].items():
        if e.get("status") not in ("review", "error", "no-resume") and not a.all_holds:
            continue
        if e.get("status") in ("routed", "duplicate"):
            continue
        row = dict(uid=uid, **e)
        try:
            c = cl.request("GET", "candidates/{}".format(uid))
            row["name"] = " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x)
            row["comeet_status"] = c.get("status")
            row["url"] = c.get("URL")
        except C.ComeetError:
            row["name"] = None
        rows.append(row)
    rows.sort(key=lambda r: r.get("time") or "")
    out({"count": len(rows), "candidates": rows})


def cmd_history(a):
    state = load_state()
    since = (datetime.now(timezone.utc) - timedelta(days=a.days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = [dict(uid=u, **e) for u, e in state["candidates"].items() if (e.get("time") or "") >= since]
    rows.sort(key=lambda r: r.get("time") or "")
    counts = {}
    for r in rows:
        counts[r.get("status")] = counts.get(r.get("status"), 0) + 1
    out({"since": since, "counts": counts, "candidates": rows})


# ---------------------------------------------------------------- CLI

def build_parser():
    p = argparse.ArgumentParser(description="People Email CV router (see module docstring).")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("pending", help="People Email candidates not handled yet")
    s.add_argument("--since", help="only candidates created after this date (YYYY-MM-DD)")
    s.add_argument("--include-review", action="store_true", help="also re-list candidates held for review")
    s.set_defaults(func=cmd_pending)

    s = sub.add_parser("positions", help="compact index of open positions")
    s.add_argument("--refresh", action="store_true", help="re-fetch every position's details")
    s.add_argument("--with-requirements", action="store_true", help="add a short requirements excerpt")
    s.set_defaults(func=cmd_positions)

    s = sub.add_parser("position", help="full details of one or more positions")
    s.add_argument("uids", nargs="+")
    s.set_defaults(func=cmd_position)

    s = sub.add_parser("fetch-cv", help="download a candidate's CV")
    s.add_argument("uid")
    s.add_argument("--out", required=True, help="folder for the file (use the session scratchpad)")
    s.set_defaults(func=cmd_fetch_cv)

    s = sub.add_parser("route", help="move a People Email candidate to a position (dry run unless --confirm)")
    s.add_argument("uid", help="candidate uid in People Email")
    s.add_argument("--position", required=True, help="target position uid")
    s.add_argument("--reason", required=True, help="one or two sentences: why this position")
    s.add_argument("--considered", help="other positions that were considered, e.g. 'Backend Engineer (US) - location'")
    s.add_argument("--confirm", action="store_true")
    s.add_argument("--force", action="store_true", help="route even if this candidate was already routed")
    s.set_defaults(func=cmd_route)

    s = sub.add_parser("hold", help="leave a candidate in People Email and remember why (local only)")
    s.add_argument("uid")
    s.add_argument("--status", required=True, choices=HOLD_STATUSES)
    s.add_argument("--reason", required=True)
    s.add_argument("--suggest", help="comma-separated position uids to suggest")
    s.set_defaults(func=cmd_hold)

    s = sub.add_parser("queue", help="candidates waiting for a decision")
    s.add_argument("--all-holds", action="store_true", help="include no-match as well")
    s.set_defaults(func=cmd_queue)

    s = sub.add_parser("history", help="what was routed or held recently")
    s.add_argument("--days", type=int, default=7)
    s.set_defaults(func=cmd_history)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        rc = args.func(args)
    except C.ComeetError as e:
        print("Error: {}".format(e), file=sys.stderr)
        return C.EXIT_ERROR
    except (OSError, ValueError) as e:
        print("Error: {}".format(e), file=sys.stderr)
        return C.EXIT_ERROR
    return C.EXIT_OK if rc is None else rc


if __name__ == "__main__":
    sys.exit(main())
