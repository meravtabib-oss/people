"""Offline tests for cv_router.py (fake Comeet, temp state folder, no network).

Run: python3 tools/comeet/cv_router_selftest.py
"""
import json, sys, io, os, contextlib, urllib.parse
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
HOME = tempfile.mkdtemp(prefix="cv-router-test-")
os.environ["CV_ROUTER_HOME"] = HOME
os.environ["COMEET_ACTIONS_LOG"] = os.path.join(HOME, "actions.log")  # keep the real audit log clean
os.environ.setdefault("COMEET_API_KEY", "test-key")
os.environ.setdefault("COMEET_SECRET", "test-secret")
os.environ["CV_ROUTER_FETCH_PAUSE"] = "0"
import comeet as C, cv_router as R
calls = []
POS = {"47.679": {"uid":"47.679","name":"People Email","status":"open","time_updated":"t"},
       "AA.1": {"uid":"AA.1","name":"Backend Engineer","status":"open","department":"Engineering","time_updated":"t1",
                "location":{"name":"Tel Aviv"},"details":[{"name":"Requirements","value":"<ul><li>5+ yrs Go</li><li>AWS</li></ul>"}]},
       "BB.2": {"uid":"BB.2","name":"Office Manager","status":"open","time_updated":"t2","details":[]}}
CAND = {"X.1": {"uid":"X.1","position_uid":"47.679","first_name":"Dana","last_name":"Levi","email":"d@e.com",
                "status":"In progress","source":{"name":"Email"},"resume":{"name":"cv.pdf","url":"https://comeet-euw-app.s3.amazonaws.com/x.pdf"}}}
def transport(req):
    u = urllib.parse.urlparse(req.full_url); path = u.path.strip("/"); m = req.get_method()
    calls.append((m, path, json.loads(req.data) if req.data else None))
    if path == "positions": body = {"positions": list(POS.values())}
    elif path.startswith("positions/") and path.endswith("/candidates"): body = {"candidates": list(CAND.values())}
    elif path.startswith("positions/"): body = POS[path.split("/")[1]]
    elif path == "candidates/X.1": body = CAND["X.1"]
    elif path == "sourcing/candidates/find_duplicates": body = [{"uid":"Z.9","position_uid":DUP}] if DUP else []
    elif m == "POST" and path == "candidates": body = {"uid": "NEW.1"}
    elif m == "POST" and path.endswith("/notes"): body = {"uid": "N.1"}
    else: return 404, {}, b'{"error":"not_found"}'
    return 200, {}, json.dumps(body).encode()
C._TRANSPORT = transport
R.resume_bytes = lambda cand: ("cv.pdf", b"%PDF-fake")
DUP = None
def run(*argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        rc = R.main(list(argv))
    return rc, buf.getvalue()
FAILED = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: FAILED.append(name)
rc, o = run("pending"); check("pending lists new CV", rc == 0 and json.loads(o)["count"] == 1)
rc, o = run("positions"); d = json.loads(o); check("index excludes inbox", rc == 0 and {p["uid"] for p in d["positions"]} == {"AA.1","BB.2"})
check("no_requirements flagged", any(p.get("no_requirements") for p in d["positions"] if p["uid"]=="BB.2"))
rc, o = run("position", "AA.1"); check("requirements as text", "- 5+ yrs Go" in json.loads(o)[0]["requirements"])
n = len(calls); rc, o = run("route", "X.1", "--position", "AA.1", "--reason", "Go & AWS")
check("route dry run exit 3, no POST", rc == 3 and not any(c[0]=="POST" for c in calls[n:]))
rc, o = run("route", "X.1", "--position", "47.679", "--reason", "x", "--confirm"); check("refuse inbox target", rc == 1)
n = len(calls); rc, o = run("route", "X.1", "--position", "AA.1", "--reason", "Go & AWS", "--considered", "BB.2: no", "--confirm")
posts = [c for c in calls[n:] if c[0]=="POST"]
check("route confirm: create + note", rc == 0 and [p[1] for p in posts] == ["candidates", "candidates/X.1/notes"])
b = posts[0][2]; check("body has position, names, resume, note", b["position_uid"]=="AA.1" and b["first_name"]=="Dana" and b["resume"]["name"]=="cv.pdf" and "Go &amp; AWS" in b["note"])
rc, o = run("pending"); check("routed one no longer pending", json.loads(o)["count"] == 0)
rc, o = run("route", "X.1", "--position", "AA.1", "--reason", "again", "--confirm"); check("no double route", rc == 1)
st = json.load(open(os.path.join(HOME, "state.json"))); check("state has no names/emails", "Dana" not in json.dumps(st) and "d@e.com" not in json.dumps(st))
DUP = "AA.1"; n = len(calls); rc, o = run("route", "X.1", "--position", "AA.1", "--reason", "x", "--confirm", "--force")
check("duplicate: no create", rc == 0 and not any(c[0]=="POST" and c[1]=="candidates" for c in calls[n:]) and json.loads(o)["duplicate"])
DUP = None
rc, o = run("hold", "X.1", "--status", "review", "--reason", "two fits", "--suggest", "AA.1,BB.2"); check("hold", rc == 0)
rc, o = run("pending", "--include-review"); check("review re-listed on request", json.loads(o)["count"] == 1)
print("\n{} failed".format(len(FAILED)))
sys.exit(1 if FAILED else 0)
