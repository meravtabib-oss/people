#!/usr/bin/env python3
"""Comeet Recruiting API tool for the Upwind People plugin (stdlib only, Python 3.9+).

Credentials live in a git-ignored `.env` (see `.env.example`), read from the
repo root or, for marketplace installs, from ~/.comeet-tool/.env:
    COMEET_API_KEY=...      # Comeet -> Integrations page (Admin/Owner)
    COMEET_SECRET=...       # issued by Comeet support
    COMEET_BASE_URL=...     # optional, defaults to https://api.comeet.co
Variables already set in the environment win over `.env`. COMEET_ENV_FILE
points at a different env file.

Safety model:
  * Reads run directly.
  * Every create/update is a DRY RUN by default: it prints the exact request
    and exits with code 3. Nothing is sent until the same command is re-run
    with --confirm.
  * DELETE requests and the Persons endpoints (delete / pseudonymize) are
    blocked in code. There is no command for them.
  * Confirmed writes are logged (no personal data) to
    ~/.comeet-tool/actions.log (override with COMEET_ACTIONS_LOG).

Usage:
    python3 comeet.py <resource> <action> [options]
    python3 comeet.py --help | <resource> --help | <resource> <action> --help

Resources: positions, openings, candidates, notes, conversations,
questionnaires, audit-logs, get (raw read), whoami, setup, selftest.

API docs: https://developers.comeet.com/reference/recruiting-api-overview
"""

import argparse
import base64
import contextlib
import copy
import hashlib
import hmac
import io
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASE_URL = "https://api.comeet.co"
TOKEN_TTL_SECONDS = 600  # Comeet tokens expire after 10 minutes
DEFAULT_MAX_ITEMS = 200
MAX_RETRIES = 3
DEFAULT_ACTOR = "Upwind People (Claude)"

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CONFIRM_REQUIRED = 3

ALLOWED_METHODS = ("GET", "POST", "PATCH")


class ComeetError(Exception):
    def __init__(self, message, status=None, code=None):
        super().__init__(message)
        self.status = status
        self.code = code


class BlockedOperation(ComeetError):
    pass


# ---------------------------------------------------------------- config / auth

def parse_env_file(path):
    """Parse KEY=VALUE lines; ignores blanks, comments and an `export ` prefix."""
    values = {}
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].strip()
        values[key.strip()] = value
    return values


HOME_ENV_FILE = Path.home() / ".comeet-tool" / ".env"
ENV_FILE_CANDIDATES = (REPO_ROOT / ".env", HOME_ENV_FILE)
# Where chat apps put uploaded files (claude.ai sandbox), searched by `setup`.
UPLOAD_DIRS = (Path("/mnt/user-data/uploads"), Path("/mnt/data"), Path.cwd())
CREDENTIAL_KEYS = ("COMEET_API_KEY", "COMEET_SECRET", "COMEET_BASE_URL", "COMEET_ACTOR_NAME")


def find_env_file():
    if os.environ.get("COMEET_ENV_FILE"):
        return os.environ["COMEET_ENV_FILE"]
    existing = [c for c in ENV_FILE_CANDIDATES if c.is_file()]
    # prefer a file that actually holds credentials, so an unrelated .env doesn't shadow it
    for candidate in existing:
        if parse_env_file(candidate).get("COMEET_API_KEY"):
            return str(candidate)
    return str(existing[0] if existing else HOME_ENV_FILE)


def load_config():
    env_file = find_env_file()
    config = parse_env_file(env_file)
    from_env = [key for key in CREDENTIAL_KEYS if os.environ.get(key)]
    for key in from_env:
        config[key] = os.environ[key]
    config.setdefault("COMEET_BASE_URL", DEFAULT_BASE_URL)
    config["_env_file"] = env_file
    config["_from_environment"] = from_env
    return config


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def make_token(api_key, secret, ttl=TOKEN_TTL_SECONDS):
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {"iss": api_key, "exp": int(time.time()) + ttl}
    signing_input = "{}.{}".format(
        _b64url(json.dumps(header, separators=(",", ":")).encode()),
        _b64url(json.dumps(payload, separators=(",", ":")).encode()),
    )
    sig = hmac.new(secret.encode(), signing_input.encode(), hashlib.sha256).digest()
    return "{}.{}".format(signing_input, _b64url(sig))


def check_allowed(method, path):
    """Hard guard: never delete or pseudonymize anything on Comeet."""
    method = method.upper()
    if method not in ALLOWED_METHODS:
        raise BlockedOperation("Blocked: {} requests are not allowed by this tool.".format(method))
    p = urllib.parse.urlparse(path).path.strip("/").lower()
    if p == "person" or p.startswith("person/") or "pseudonymize" in p:
        raise BlockedOperation("Blocked: the Persons endpoints (delete / pseudonymize) are not supported.")


# ---------------------------------------------------------------- HTTP client

def default_transport(req):
    """Send a request; return (status, headers, body_bytes) without raising on HTTP errors."""
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read()
    except urllib.error.URLError as e:
        raise ComeetError("Could not reach the Comeet API: {}".format(e.reason))


_TRANSPORT = default_transport  # swapped out by selftest


class Comeet:
    def __init__(self, api_key, secret, base_url=DEFAULT_BASE_URL, transport=None):
        self.api_key = api_key
        self.secret = secret
        self.base_url = base_url.rstrip("/")
        self.transport = transport or _TRANSPORT

    def url(self, path, params=None):
        if path.startswith("http://") or path.startswith("https://"):
            # next_page links: only follow them on the configured Comeet host
            if urllib.parse.urlparse(path).netloc != urllib.parse.urlparse(self.base_url).netloc:
                raise BlockedOperation("Refusing to follow a link to another host: {}".format(path))
            url = path
        else:
            url = "{}/{}".format(self.base_url, path.lstrip("/"))
        query = [(k, v) for k, v in _flatten_params(params)]
        if query:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(query, safe=":,")
        return url

    def request(self, method, path, params=None, body=None, headers=None):
        method = method.upper()
        url = self.url(path, params)
        check_allowed(method, url)
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(MAX_RETRIES + 1):
            req = urllib.request.Request(url, data=data, method=method)
            req.add_header("Authorization", "Bearer " + make_token(self.api_key, self.secret))
            req.add_header("Accept", "application/json")
            if data is not None:
                req.add_header("Content-Type", "application/json")
            for k, v in (headers or {}).items():
                req.add_header(k, v)
            status, resp_headers, raw = self.transport(req)
            # 429 means the request was not processed, so retrying is safe for
            # writes too. 5xx is only retried for reads (a write may have landed).
            retryable = status == 429 or (status >= 500 and method == "GET")
            if retryable and attempt < MAX_RETRIES:
                time.sleep(_retry_delay(resp_headers, attempt))
                continue
            if status >= 400:
                raise _api_error(method, url, status, raw)
            if not raw:
                return {}
            try:
                return json.loads(raw)
            except ValueError:
                raise ComeetError("Comeet returned a web page instead of data for {} {} (HTTP {}). "
                                  "This usually means a temporary block after too many requests; "
                                  "wait a few minutes and try again.".format(method, url, status), status)

    def list_all(self, path, params=None, max_items=DEFAULT_MAX_ITEMS):
        items, truncated = [], False
        next_path, next_params = path, params
        while next_path:
            page = self.request("GET", next_path, next_params)
            items.extend(_extract_list(page))
            next_path = page.get("next_page") if isinstance(page, dict) else None
            next_params = None  # next_page already carries the query string
            if max_items and len(items) >= max_items:
                truncated = bool(next_path) or len(items) > max_items
                items = items[:max_items]
                break
        return {"count": len(items), "truncated": truncated, "items": items}


def _flatten_params(params):
    for key, value in (params or {}).items():
        if value is None or value == "":
            continue
        if isinstance(value, (list, tuple)):
            for v in value:
                yield key, v
        elif isinstance(value, bool):
            yield key, "true" if value else "false"
        else:
            yield key, value


def _retry_delay(headers, attempt):
    try:
        return min(float(headers.get("Retry-After") or headers.get("retry-after")), 30.0)
    except (TypeError, ValueError):
        return 2.0 * (2 ** attempt)


def _api_error(method, url, status, raw):
    path = urllib.parse.urlparse(url).path
    try:
        payload = json.loads(raw)
    except ValueError:
        payload = None
    if isinstance(payload, dict) and (payload.get("error") or payload.get("message")):
        code = payload.get("error")
        extra = {k: v for k, v in payload.items() if k not in ("status", "error", "message")}
        msg = "Comeet {} {} -> HTTP {} {}: {}".format(method, path, status, code or "", payload.get("message", ""))
        if extra:
            msg += " " + json.dumps(extra)
        return ComeetError(msg, status, code)
    text = (raw or b"").decode(errors="replace")[:300]
    return ComeetError("Comeet {} {} -> HTTP {}: {}".format(method, path, status, text), status)


_LIST_KEYS = ("positions", "openings", "candidates", "questionnaires", "events",
              "audit_logs", "logs", "data", "items", "results")


def _extract_list(page):
    if isinstance(page, list):
        return page
    if not isinstance(page, dict):
        return []
    for key in _LIST_KEYS:
        if isinstance(page.get(key), list):
            return page[key]
    lists = [v for v in page.values() if isinstance(v, list)]
    if lists:
        return lists[0]
    # a single object (e.g. one audit event) rather than a page
    return [page] if page and "next_page" not in page else []


# ---------------------------------------------------------------- helpers

def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso(value):
    """Accept YYYY-MM-DD or a full timestamp; return Comeet's YYYY-MM-DDTHH:mm:ssZ."""
    if value is None:
        return None
    if len(value) == 10:
        return value + "T00:00:00Z"
    return value


def csv_list(value):
    return [v.strip() for v in value.split(",") if v.strip()] if value else None


def include_param(value):
    """Comeet reads `include` as one comma-separated value; repeated keys keep only the last one."""
    items = csv_list(value)
    return ",".join(items) if items else None


def to_bool(value):
    if value is None:
        return None
    v = value.strip().lower()
    if v in ("true", "yes", "1"):
        return True
    if v in ("false", "no", "0"):
        return False
    raise ComeetError("Expected true/false, got {!r}".format(value))


def split_name(full):
    parts = (full or "").split()
    return (parts[0] if parts else ""), " ".join(parts[1:])


def set_path(body, dotted, value):
    if value is None:
        return
    keys = dotted.split(".")
    node = body
    for k in keys[:-1]:
        node = node.setdefault(k, {})
    node[keys[-1]] = value


def load_body(data_arg):
    if not data_arg:
        return {}
    raw = sys.stdin.read() if data_arg == "-" else Path(data_arg).read_text(encoding="utf-8")
    body = json.loads(raw)
    if not isinstance(body, dict):
        raise ComeetError("--data must contain a JSON object")
    return body


def require(body, *dotted):
    missing = []
    for d in dotted:
        node = body
        for k in d.split("."):
            node = node.get(k) if isinstance(node, dict) else None
        if node in (None, ""):
            missing.append(d)
    if missing:
        raise ComeetError("Missing required field(s): {}".format(", ".join(missing)))


def encode_file(path):
    p = Path(path)
    return {"name": p.name, "file": base64.b64encode(p.read_bytes()).decode("ascii")}


def redact_for_preview(body):
    """Shorten base64 file payloads so the preview stays readable."""
    def walk(node):
        if isinstance(node, dict):
            return {k: ("<base64, {} chars>".format(len(v)) if k == "file" and isinstance(v, str) and len(v) > 80
                        else walk(v)) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node
    return walk(copy.deepcopy(body))


def emit(obj, pretty):
    json.dump(obj, sys.stdout, ensure_ascii=False, indent=2 if pretty else None)
    sys.stdout.write("\n")


def get_client():
    cfg = load_config()
    if not cfg.get("COMEET_API_KEY") or not cfg.get("COMEET_SECRET"):
        raise ComeetError(
            "Missing Comeet credentials (looked in {}). Run `comeet.py setup` to see what's missing, "
            "or `comeet.py setup --from <your .env file>` to install one.".format(cfg["_env_file"])
        )
    return Comeet(cfg["COMEET_API_KEY"], cfg["COMEET_SECRET"], cfg["COMEET_BASE_URL"])


def actor_name():
    return load_config().get("COMEET_ACTOR_NAME") or DEFAULT_ACTOR


def log_action(method, path, result):
    log_path = Path(os.environ.get("COMEET_ACTIONS_LOG") or Path.home() / ".comeet-tool" / "actions.log")
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        uid = result.get("uid") if isinstance(result, dict) else None
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"time": now_iso(), "method": method, "path": path, "result_uid": uid}) + "\n")
    except OSError:
        pass  # logging must never break a completed write


def perform_write(args, method, path, body, fallback_path=None):
    """Dry run unless --confirm; then send, log and print the result."""
    check_allowed(method, path)
    if not body:
        raise ComeetError("Nothing to send: provide --data or field flags.")
    if not args.confirm:
        base = load_config()["COMEET_BASE_URL"].rstrip("/")
        emit({
            "dry_run": True,
            "method": method,
            "url": "{}/{}".format(base, path.lstrip("/")),
            "body": redact_for_preview(body),
        }, True)
        print("\nDRY RUN - nothing was sent to Comeet. Re-run the same command with --confirm to execute.",
              file=sys.stderr)
        return EXIT_CONFIRM_REQUIRED
    client = get_client()
    try:
        result = client.request(method, path, body=body)
    except ComeetError as e:
        if e.status == 404 and fallback_path:
            path = fallback_path
            result = client.request(method, path, body=body)
        else:
            raise
    log_action(method, path, result)
    emit(result, args.pretty)
    return EXIT_OK


def message_from_args(args):
    from_first, from_last = split_name(args.from_name)
    to_first, to_last = split_name(args.to_name)
    msg = {
        "time_sent": iso(args.time_sent) or now_iso(),
        "body": args.body,
        "from": {"type": args.from_type, "first_name": from_first, "last_name": from_last or None,
                 "email": args.from_email},
        "to": [{"type": args.to_type, "first_name": to_first, "last_name": to_last or None,
                "email": args.to_email, "status": "Sent"}],
    }
    if args.subject:
        msg["subject"] = args.subject
    # drop empty optional contact fields
    for contact in [msg["from"]] + msg["to"]:
        for k in [k for k, v in contact.items() if v in (None, "")]:
            del contact[k]
    return msg


# ---------------------------------------------------------------- command handlers

def cmd_positions_list(a):
    params = {
        "status": a.status,
        "is_published": to_bool(a.published),
        "is_discreet": to_bool(a.discreet),
        "is_template": to_bool(a.template),
        "include_employee_only": True if a.employee_only else None,
        "time_last_updated:after": iso(a.updated_after),
        "time_last_updated:before": iso(a.updated_before),
    }
    emit(get_client().list_all("positions", params, a.max_items), a.pretty)


def cmd_positions_get(a):
    emit(get_client().request("GET", "positions/{}".format(a.uid), {"include": include_param(a.include)}), a.pretty)


def _position_fields(a, body):
    set_path(body, "name", a.name)
    set_path(body, "is_discreet", to_bool(a.discreet))
    set_path(body, "department", a.department)
    set_path(body, "experience_level", a.experience_level)
    set_path(body, "employment_type", a.employment_type)
    set_path(body, "is_talent_pool", to_bool(a.talent_pool))
    set_path(body, "location.uid", a.location_uid)
    set_path(body, "users.lead_recruiter.email", a.lead_recruiter)
    set_path(body, "users.hiring_manager.email", a.hiring_manager)
    set_path(body, "users.lead_recruiting_coordinator.email", a.coordinator)
    set_path(body, "salary_range.min", a.salary_min)
    set_path(body, "salary_range.max", a.salary_max)
    set_path(body, "salary_range.currency_code", a.currency)
    set_path(body, "salary_range.period", a.period)
    if a.questionnaires:
        body["questionnaire_uids"] = csv_list(a.questionnaires)
    return body


def cmd_positions_create(a):
    body = _position_fields(a, load_body(a.data))
    set_path(body, "status", a.status)
    if a.allow_fallback:
        body["allow_fallback"] = True
    require(body, "name", "status", "is_discreet", "users.lead_recruiter.email", "users.hiring_manager.email")
    return perform_write(a, "POST", "positions/", body)


def cmd_positions_update(a):
    body = _position_fields(a, load_body(a.data))
    # Docs give the singular path; fall back to the plural form on 404.
    return perform_write(a, "PATCH", "position/{}".format(a.uid), body,
                         fallback_path="positions/{}".format(a.uid))


def cmd_openings_list(a):
    params = {
        "status": a.status,
        "position_uid": a.position,
        "hired_candidate_uid": a.hired_candidate,
        "time_created:after": iso(a.created_after),
        "time_created:before": iso(a.created_before),
        "time_updated:after": iso(a.updated_after),
        "time_updated:before": iso(a.updated_before),
        "time_last_status_change:after": iso(a.status_changed_after),
        "time_last_status_change:before": iso(a.status_changed_before),
    }
    emit(get_client().list_all("openings", params, a.max_items), a.pretty)


def cmd_openings_get(a):
    emit(get_client().request("GET", "openings/{}".format(a.uid)), a.pretty)


def cmd_openings_create(a):
    body = load_body(a.data)
    set_path(body, "position_uid", a.position)
    set_path(body, "name", a.name)
    set_path(body, "time_expected_hire", a.expected_hire)
    set_path(body, "reason", a.reason)
    set_path(body, "time_opened", iso(a.opened_at))
    body.setdefault("status", "Open")
    if a.approved:
        body["approval_status"] = "APPROVED"
        body.setdefault("time_approved", now_iso())
    require(body, "position_uid", "name", "time_expected_hire", "reason", "status")
    return perform_write(a, "POST", "openings/", body)


def cmd_candidates_list(a):
    params = {
        "status": a.status,
        "time_created:after": iso(a.created_after),
        "time_created:before": iso(a.created_before),
        "time_last_status_change:after": iso(a.status_changed_after),
        "time_last_status_change:before": iso(a.status_changed_before),
        "time_hiring_process_updated:after": iso(a.updated_after),
        "time_hiring_process_updated:before": iso(a.updated_before),
        "time_person_last_activity:after": iso(a.activity_after),
        "time_person_last_activity:before": iso(a.activity_before),
        "deleted": to_bool(a.deleted),
    }
    if a.position:
        path = "positions/{}/candidates".format(a.position)
    else:
        path = "candidates"
    emit(get_client().list_all(path, params, a.max_items), a.pretty)


def cmd_candidates_get(a):
    headers = {"IDENTIFIER-TYPE": "REAL_ID"} if a.real_id else None
    result = get_client().request("GET", "candidates/{}".format(a.uid),
                                  {"include": include_param(a.include)}, headers=headers)
    emit(result, a.pretty)


def cmd_candidates_duplicates(a):
    params = {
        "first_name": a.first_name, "middle_name": a.middle_name, "last_name": a.last_name,
        "email": a.email, "phone_number": a.phone, "linkedin_url": a.linkedin,
    }
    if not any(params.values()):
        raise ComeetError("Give at least one of --first-name/--last-name/--email/--phone/--linkedin")
    emit(get_client().request("GET", "sourcing/candidates/find_duplicates", params), a.pretty)


def _candidate_contact_fields(a, body):
    set_path(body, "first_name", a.first_name)
    set_path(body, "middle_name", a.middle_name)
    set_path(body, "last_name", a.last_name)
    set_path(body, "email", a.email)
    set_path(body, "phone", a.phone)
    set_path(body, "mobile_phone", a.mobile)
    set_path(body, "linkedin_url", a.linkedin)
    set_path(body, "prospect_status", a.prospect_status)
    return body


def cmd_candidates_create(a):
    body = _candidate_contact_fields(a, load_body(a.data))
    set_path(body, "position_uid", a.position)
    set_path(body, "note", a.note)
    set_path(body, "salary_expectations", a.salary_expectations)
    if a.resume:
        body["resume"] = encode_file(a.resume)
    if a.source_contact_email:
        sc = body.setdefault("source_contact", {})
        sc["email"] = a.source_contact_email
        set_path(sc, "full_name", a.source_contact_name)
    require(body, "position_uid", "first_name", "last_name")
    return perform_write(a, "POST", "candidates", body)


def cmd_candidates_update(a):
    body = _candidate_contact_fields(a, load_body(a.data))
    if body and "updated_by" not in body:
        name = a.updated_by_name or actor_name()
        body["updated_by"] = ({"type": "user", "name": name, "email": a.updated_by_email}
                              if a.updated_by_email else {"type": "app", "name": name})
    return perform_write(a, "PATCH", "candidates/{}".format(a.uid), body)


def cmd_notes_create(a):
    body = load_body(a.data)
    set_path(body, "text", a.text)
    body.setdefault("time_created", now_iso())
    if "created_by" not in body:
        first, last = split_name(a.author_name or actor_name())
        created_by = {"type": "user" if a.author_email else "app", "first_name": first}
        set_path(created_by, "last_name", last or None)
        set_path(created_by, "email", a.author_email)
        body["created_by"] = created_by
    require(body, "text", "time_created", "created_by.type", "created_by.first_name")
    return perform_write(a, "POST", "candidates/{}/notes".format(a.candidate), body)


def cmd_conversations_create(a):
    body = load_body(a.data)
    set_path(body, "conversation_type", a.type)
    set_path(body, "visibility", a.visibility)
    if a.body and "messages" not in body:
        body["messages"] = [message_from_args(a)]
    require(body, "conversation_type", "visibility", "messages")
    return perform_write(a, "POST", "candidates/{}/conversations".format(a.candidate), body)


def cmd_conversations_add_message(a):
    body = load_body(a.data)
    if not body:
        body = message_from_args(a) if a.body else {}
    require(body, "time_sent", "body", "from", "to")
    return perform_write(a, "POST", "conversations/{}/messages".format(a.conversation), body)


def cmd_questionnaires_list(a):
    emit(get_client().list_all("questionnaires", None, a.max_items), a.pretty)


def cmd_audit_logs_list(a):
    params = {
        "time_last_updated:after": iso(a.after),
        "event_types": a.event_types,
        "actions": a.actions,
    }
    emit(get_client().list_all("audit-logs", params, a.max_items), a.pretty)


def cmd_get(a):
    params = {}
    for kv in a.params:
        if "=" not in kv:
            raise ComeetError("Query params must be key=value, got {!r}".format(kv))
        k, v = kv.split("=", 1)
        params.setdefault(k, []).append(v)
    emit(get_client().request("GET", a.path, params), a.pretty)


def cmd_whoami(a):
    cfg = load_config()
    client = get_client()
    page = client.request("GET", "positions", {"status": "open"})
    emit({
        "ok": True,
        "base_url": client.base_url,
        "env_file": cfg["_env_file"],
        "api_key": client.api_key[:4] + "…" if len(client.api_key) > 4 else "set",
        "open_positions_on_first_page": len(_extract_list(page)),
    }, True)


def find_uploaded_env_files():
    """Small files in the upload folders that look like a Comeet env file (paths only)."""
    found = []
    for folder in UPLOAD_DIRS:
        if not folder.is_dir():
            continue
        for p in sorted(folder.iterdir()):
            try:
                if p.is_file() and p.stat().st_size < 64 * 1024 and parse_env_file(p).get("COMEET_API_KEY"):
                    found.append(str(p))
            except (OSError, UnicodeDecodeError):
                continue
    return found


def cmd_setup(a):
    """Report credential status, or install an uploaded env file. Never prints secret values."""
    if not a.source:
        cfg = load_config()
        ok = bool(cfg.get("COMEET_API_KEY") and cfg.get("COMEET_SECRET"))
        emit({
            "configured": ok,
            "env_file": cfg["_env_file"] if Path(cfg["_env_file"]).is_file() else None,
            "from_environment_variables": cfg["_from_environment"],
            "COMEET_API_KEY": "set" if cfg.get("COMEET_API_KEY") else "missing",
            "COMEET_SECRET": "set" if cfg.get("COMEET_SECRET") else "missing",
            "base_url": cfg["COMEET_BASE_URL"],
            "uploaded_env_files": [] if ok else find_uploaded_env_files(),
        }, True)
        return EXIT_OK if ok else EXIT_ERROR

    source = Path(a.source).expanduser()
    if not source.is_file():
        raise ComeetError("File not found: {}".format(source))
    values = parse_env_file(source)
    missing = [k for k in ("COMEET_API_KEY", "COMEET_SECRET") if not values.get(k)]
    if missing:
        raise ComeetError("{} has no value for: {}".format(source.name, ", ".join(missing)))

    # keep only the Comeet keys, so unrelated secrets in the uploaded file aren't copied
    content = "".join("{}={}\n".format(k, values[k]) for k in CREDENTIAL_KEYS if values.get(k))
    target = Path(os.environ.get("COMEET_ENV_FILE") or HOME_ENV_FILE)
    if target.is_file() and target.read_text(encoding="utf-8") != content and not a.force:
        raise ComeetError("{} already exists with different values. Re-run with --force to replace it."
                          .format(target))
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    target.chmod(0o600)

    result = {"saved": True, "env_file": str(target),
              "keys": [k for k in CREDENTIAL_KEYS if values.get(k)]}
    rc = EXIT_OK
    if not a.no_verify:
        try:
            get_client().request("GET", "positions", {"status": "open"})
            result["verified"] = True
        except ComeetError as e:
            result.update(verified=False, error=str(e))
            rc = EXIT_ERROR
    emit(result, True)
    return rc


# ---------------------------------------------------------------- selftest

def cmd_selftest(a):
    global _TRANSPORT
    results = []

    def check(name, cond):
        results.append((name, bool(cond)))

    # JWT
    tok = make_token("key123", "s3cret")
    h, p, s = tok.split(".")
    pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
    claims = json.loads(base64.urlsafe_b64decode(pad(p)))
    expected = _b64url(hmac.new(b"s3cret", "{}.{}".format(h, p).encode(), hashlib.sha256).digest())
    check("jwt: HS256 header", json.loads(base64.urlsafe_b64decode(pad(h)))["alg"] == "HS256")
    check("jwt: iss is the api key", claims["iss"] == "key123")
    check("jwt: exp ~10 minutes", 590 <= claims["exp"] - time.time() <= 601)
    check("jwt: signature", s == expected)

    # .env parsing
    with tempfile.TemporaryDirectory() as d:
        env = Path(d) / ".env"
        env.write_text('# c\nexport COMEET_API_KEY="abc"\nCOMEET_SECRET=xyz # note\n\nBAD LINE\n')
        parsed = parse_env_file(env)
        check(".env: quotes/export/comments", parsed == {"COMEET_API_KEY": "abc", "COMEET_SECRET": "xyz"})

    # guard
    def blocked(method, path):
        try:
            check_allowed(method, path)
            return False
        except BlockedOperation:
            return True
    check("guard: DELETE blocked", blocked("DELETE", "candidates/1"))
    check("guard: PUT blocked", blocked("PUT", "candidates/1"))
    check("guard: person/ blocked", blocked("POST", "person/abc"))
    check("guard: pseudonymize blocked", blocked("POST", "https://api.comeet.co/person/x/pseudonymize"))
    check("guard: GET positions allowed", not blocked("GET", "positions"))

    calls = []

    def fake(responses):
        queue = list(responses)

        def transport(req):
            calls.append((req.get_method(), req.full_url, req.data, dict(req.header_items())))
            status, body = queue.pop(0)
            return status, {}, json.dumps(body).encode()
        return transport

    saved_env = {k: os.environ.get(k) for k in ("COMEET_API_KEY", "COMEET_SECRET", "COMEET_ACTIONS_LOG",
                                                 "COMEET_BASE_URL", "COMEET_ENV_FILE")}
    saved_transport = _TRANSPORT
    try:
        with tempfile.TemporaryDirectory() as d:
            os.environ.update({"COMEET_API_KEY": "k", "COMEET_SECRET": "s",
                               "COMEET_BASE_URL": DEFAULT_BASE_URL,
                               "COMEET_ACTIONS_LOG": str(Path(d) / "actions.log"),
                               "COMEET_ENV_FILE": str(Path(d) / "missing.env")})
            quiet = lambda argv: _run_quiet(argv)  # noqa: E731

            # dry run never touches the network
            _TRANSPORT = fake([])
            rc = quiet(["notes", "create", "--candidate", "c1", "--text", "hi"])
            check("write: dry run exits 3", rc == EXIT_CONFIRM_REQUIRED)
            check("write: dry run sends nothing", not calls)

            # confirmed write
            _TRANSPORT = fake([(200, {"uid": "n1"})])
            rc = quiet(["notes", "create", "--candidate", "c1", "--text", "hi", "--confirm"])
            check("write: --confirm sends POST", rc == 0 and calls and calls[-1][0] == "POST"
                  and calls[-1][1].endswith("/candidates/c1/notes"))
            check("write: bearer token", calls and calls[-1][3].get("Authorization", "").startswith("Bearer "))
            check("write: action logged", "n1" in (Path(d) / "actions.log").read_text())

            # missing required fields rejected before anything is sent
            calls.clear()
            rc = quiet(["positions", "create", "--name", "X", "--confirm"])
            check("write: required fields enforced", rc == EXIT_ERROR and not calls)

            # pagination follows next_page
            calls.clear()
            _TRANSPORT = fake([
                (200, {"candidates": [{"uid": 1}, {"uid": 2}], "next_page": DEFAULT_BASE_URL + "/candidates?p=2"}),
                (200, {"candidates": [{"uid": 3}], "next_page": None}),
            ])
            out = Comeet("k", "s").list_all("candidates", {"status": "In progress"})
            check("list: follows next_page", out["count"] == 3 and len(calls) == 2)
            check("list: filter param encoded", "status=In+progress" in calls[0][1])

            # foreign next_page host refused
            _TRANSPORT = fake([(200, {"candidates": [], "next_page": "https://evil.example/x"})])
            try:
                Comeet("k", "s").list_all("candidates")
                check("list: foreign host refused", False)
            except BlockedOperation:
                check("list: foreign host refused", True)

            # position update falls back to plural path on 404
            calls.clear()
            _TRANSPORT = fake([(404, {"status": 404, "error": "not_found", "message": "x"}), (200, {"uid": "p1"})])
            rc = quiet(["positions", "update", "p1", "--name", "New", "--confirm"])
            check("update: 404 falls back to /positions/", rc == 0 and calls[-1][1].endswith("/positions/p1"))

            # writes are not retried on 5xx
            calls.clear()
            _TRANSPORT = fake([(500, {"status": 500, "error": "x", "message": "boom"}), (200, {})])
            rc = quiet(["notes", "create", "--candidate", "c1", "--text", "hi", "--confirm"])
            check("write: no retry on 5xx", rc == EXIT_ERROR and len(calls) == 1)

            # setup installs only the Comeet keys, private, and won't silently overwrite
            upload = Path(d) / "comeet.env"
            upload.write_text("COMEET_API_KEY=k1\nCOMEET_SECRET=s1\nOTHER_TOKEN=zzz\n")
            target = Path(d) / "installed" / ".env"
            os.environ["COMEET_ENV_FILE"] = str(target)
            rc = quiet(["setup", "--from", str(upload), "--no-verify"])
            saved = target.read_text() if target.is_file() else ""
            check("setup: installs env file", rc == 0 and "COMEET_SECRET=s1" in saved)
            check("setup: drops unrelated keys", "OTHER_TOKEN" not in saved)
            check("setup: file is private (600)", target.is_file() and (target.stat().st_mode & 0o777) == 0o600)
            upload.write_text("COMEET_API_KEY=k2\nCOMEET_SECRET=s2\n")
            rc = quiet(["setup", "--from", str(upload), "--no-verify"])
            check("setup: no overwrite without --force", rc == EXIT_ERROR and "k1" in target.read_text())
            rc = quiet(["setup", "--from", str(upload), "--no-verify", "--force"])
            check("setup: --force replaces", rc == 0 and "k2" in target.read_text())
            upload.write_text("COMEET_API_KEY=k3\n")
            check("setup: rejects missing secret", quiet(["setup", "--from", str(upload), "--no-verify"]) == EXIT_ERROR)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                main(["setup"])
            check("setup: status hides values", "s2" not in out.getvalue() and '"configured": true' in out.getvalue())
    finally:
        _TRANSPORT = saved_transport
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    for name, ok in results:
        print("{} {}".format("PASS" if ok else "FAIL", name))
    failed = [n for n, ok in results if not ok]
    print("\n{} passed, {} failed".format(len(results) - len(failed), len(failed)))
    return EXIT_ERROR if failed else EXIT_OK


def _run_quiet(argv):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return main(argv)


# ---------------------------------------------------------------- CLI

def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--pretty", action="store_true", help="indent JSON output")

    listing = argparse.ArgumentParser(add_help=False)
    listing.add_argument("--max-items", type=int, default=DEFAULT_MAX_ITEMS,
                         help="stop after this many records (default %(default)s, 0 = all)")

    write = argparse.ArgumentParser(add_help=False)
    write.add_argument("--data", help="JSON body file, or - for stdin; flags override its fields")
    write.add_argument("--confirm", action="store_true",
                       help="actually send the request (without it: dry run preview, exit 3)")

    def window(p, name, help_name):
        p.add_argument("--{}-after".format(name), help="{} after (YYYY-MM-DD or ISO)".format(help_name))
        p.add_argument("--{}-before".format(name), help="{} before (YYYY-MM-DD or ISO)".format(help_name))

    parser = argparse.ArgumentParser(prog="comeet.py", description="Comeet Recruiting API tool (Upwind People).")
    res = parser.add_subparsers(dest="resource", required=True, metavar="resource")

    # positions
    pos = res.add_parser("positions", help="positions: list, get, create, update").add_subparsers(
        dest="action", required=True, metavar="action")
    p = pos.add_parser("list", parents=[common, listing], help="list positions")
    p.add_argument("--status", help="comma list: open, on hold, closed")
    p.add_argument("--published", help="true/false")
    p.add_argument("--discreet", help="true/false")
    p.add_argument("--template", help="true/false")
    p.add_argument("--employee-only", action="store_true", help="include positions published only for employees")
    window(p, "updated", "last updated")
    p.set_defaults(func=cmd_positions_list)

    p = pos.add_parser("get", parents=[common], help="get one position")
    p.add_argument("uid")
    p.add_argument("--include", help="comma list, e.g. details,internal_requirements")
    p.set_defaults(func=cmd_positions_get)

    def position_flags(p, create):
        p.add_argument("--name")
        p.add_argument("--discreet", help="true/false")
        p.add_argument("--department")
        p.add_argument("--experience-level")
        p.add_argument("--employment-type")
        p.add_argument("--talent-pool", help="true/false")
        p.add_argument("--location-uid")
        p.add_argument("--lead-recruiter", metavar="EMAIL")
        p.add_argument("--hiring-manager", metavar="EMAIL")
        p.add_argument("--coordinator", metavar="EMAIL", help="lead recruiting coordinator")
        p.add_argument("--salary-min", type=int)
        p.add_argument("--salary-max", type=int)
        p.add_argument("--currency", help="ISO 4217, e.g. ILS, USD")
        p.add_argument("--period", help="hourly, weekly, monthly, annually")
        p.add_argument("--questionnaires", help="comma list of questionnaire uids")
        if create:
            p.add_argument("--status", help="open, on hold, closed")
            p.add_argument("--allow-fallback", action="store_true",
                           help="assign the earliest Owner if a user email doesn't match")

    p = pos.add_parser("create", parents=[common, write], help="create a position (dry run unless --confirm)")
    position_flags(p, create=True)
    p.set_defaults(func=cmd_positions_create)

    p = pos.add_parser("update", parents=[common, write], help="update a position (dry run unless --confirm)")
    p.add_argument("uid")
    position_flags(p, create=False)
    p.set_defaults(func=cmd_positions_update)

    # openings
    op = res.add_parser("openings", help="openings: list, get, create").add_subparsers(
        dest="action", required=True, metavar="action")
    p = op.add_parser("list", parents=[common, listing], help="list openings")
    p.add_argument("--status", help="comma list")
    p.add_argument("--position", metavar="UID")
    p.add_argument("--hired-candidate", metavar="UID")
    window(p, "created", "created")
    window(p, "updated", "updated")
    window(p, "status-changed", "status changed")
    p.set_defaults(func=cmd_openings_list)

    p = op.add_parser("get", parents=[common], help="get one opening")
    p.add_argument("uid")
    p.set_defaults(func=cmd_openings_get)

    p = op.add_parser("create", parents=[common, write], help="create an opening (dry run unless --confirm)")
    p.add_argument("--position", metavar="UID")
    p.add_argument("--name")
    p.add_argument("--expected-hire", metavar="DATE", help="expected hire date, YYYY-MM-DD")
    p.add_argument("--reason", help="New, Replacement hire, Temporary replacement")
    p.add_argument("--opened-at", metavar="DATE")
    p.add_argument("--approved", action="store_true", help="mark as APPROVED (time_approved = now)")
    p.set_defaults(func=cmd_openings_create)

    # candidates
    ca = res.add_parser("candidates", help="candidates: list, get, duplicates, create, update").add_subparsers(
        dest="action", required=True, metavar="action")
    p = ca.add_parser("list", parents=[common, listing], help="list candidates (all, or one position)")
    p.add_argument("--position", metavar="UID", help="only candidates in this position")
    p.add_argument("--status", help="comma list: In progress, On hold, Awaiting Decision, Rejected, Withdrawn, Hired")
    window(p, "created", "created")
    window(p, "status-changed", "status changed")
    window(p, "updated", "hiring process updated")
    window(p, "activity", "person last activity")
    p.add_argument("--deleted", help="true/false")
    p.set_defaults(func=cmd_candidates_list)

    p = ca.add_parser("get", parents=[common], help="get one candidate")
    p.add_argument("uid")
    p.add_argument("--include", help="comma list of optional fields")
    p.add_argument("--real-id", action="store_true", help="uid is the ID from the Comeet UI URL")
    p.set_defaults(func=cmd_candidates_get)

    p = ca.add_parser("duplicates", parents=[common], help="find possible duplicates before creating")
    p.add_argument("--first-name")
    p.add_argument("--middle-name")
    p.add_argument("--last-name")
    p.add_argument("--email")
    p.add_argument("--phone")
    p.add_argument("--linkedin")
    p.set_defaults(func=cmd_candidates_duplicates)

    def contact_flags(p):
        p.add_argument("--first-name")
        p.add_argument("--middle-name")
        p.add_argument("--last-name")
        p.add_argument("--email")
        p.add_argument("--phone")
        p.add_argument("--mobile")
        p.add_argument("--linkedin")
        p.add_argument("--prospect-status",
                       help="Sourced, Contacted, Responded, Interested, Not interested, Do not contact")

    p = ca.add_parser("create", parents=[common, write], help="create a candidate (dry run unless --confirm)")
    p.add_argument("--position", metavar="UID")
    contact_flags(p)
    p.add_argument("--note", help="plain-text note added on creation")
    p.add_argument("--salary-expectations")
    p.add_argument("--resume", metavar="PATH", help="pdf/doc/docx to attach")
    p.add_argument("--source-contact-email")
    p.add_argument("--source-contact-name")
    p.set_defaults(func=cmd_candidates_create)

    p = ca.add_parser("update", parents=[common, write],
                      help="update a candidate's contact details (dry run unless --confirm)")
    p.add_argument("uid")
    contact_flags(p)
    p.add_argument("--updated-by-name", help="defaults to COMEET_ACTOR_NAME")
    p.add_argument("--updated-by-email", help="if set, recorded as a Comeet user")
    p.set_defaults(func=cmd_candidates_update)

    # notes
    no = res.add_parser("notes", help="notes: create").add_subparsers(dest="action", required=True, metavar="action")
    p = no.add_parser("create", parents=[common, write], help="add a note to a candidate (dry run unless --confirm)")
    p.add_argument("--candidate", metavar="UID", required=True)
    p.add_argument("--text", help="note text (HTML: <b>, <i>, <u> only)")
    p.add_argument("--author-name", help="defaults to COMEET_ACTOR_NAME")
    p.add_argument("--author-email", help="if set, recorded as a Comeet user")
    p.set_defaults(func=cmd_notes_create)

    # conversations
    co = res.add_parser("conversations", help="conversations: create, add-message").add_subparsers(
        dest="action", required=True, metavar="action")

    def message_flags(p):
        p.add_argument("--subject")
        p.add_argument("--body", help="message body (HTML: <b>, <i>, <u>, <a> only)")
        p.add_argument("--from-name")
        p.add_argument("--from-email")
        p.add_argument("--from-type", default="user", help="user, candidate, source_contact, other")
        p.add_argument("--to-name")
        p.add_argument("--to-email")
        p.add_argument("--to-type", default="candidate", help="user, candidate, source_contact, other")
        p.add_argument("--time-sent", help="defaults to now")

    p = co.add_parser("create", parents=[common, write],
                      help="log a conversation on a candidate (dry run unless --confirm)")
    p.add_argument("--candidate", metavar="UID", required=True)
    p.add_argument("--type", help="email, chat, SMS, InMail")
    p.add_argument("--visibility", help="All, Managers/Recruiters, Recruiters")
    message_flags(p)
    p.set_defaults(func=cmd_conversations_create)

    p = co.add_parser("add-message", parents=[common, write],
                      help="add a message to a conversation (dry run unless --confirm)")
    p.add_argument("--conversation", metavar="UID", required=True)
    message_flags(p)
    p.set_defaults(func=cmd_conversations_add_message)

    # questionnaires / audit logs
    qu = res.add_parser("questionnaires", help="questionnaires: list").add_subparsers(
        dest="action", required=True, metavar="action")
    p = qu.add_parser("list", parents=[common, listing], help="list company questionnaires")
    p.set_defaults(func=cmd_questionnaires_list)

    au = res.add_parser("audit-logs", help="audit-logs: list (last 30 days)").add_subparsers(
        dest="action", required=True, metavar="action")
    p = au.add_parser("list", parents=[common, listing], help="list audit events")
    p.add_argument("--after", help="events after (YYYY-MM-DD or ISO)")
    p.add_argument("--event-types", help="comma list: authentication, user, company, integration, data_export, candidate")
    p.add_argument("--actions", help="comma list, e.g. user_login,exported_csv,candidate_file_downloaded")
    p.set_defaults(func=cmd_audit_logs_list)

    # utilities
    p = res.add_parser("get", parents=[common], help="raw read-only GET of any API path")
    p.add_argument("path")
    p.add_argument("params", nargs="*", help="key=value query params")
    p.set_defaults(func=cmd_get)

    p = res.add_parser("whoami", parents=[common], help="check credentials and connectivity")
    p.set_defaults(func=cmd_whoami)

    p = res.add_parser("setup", parents=[common],
                       help="show credential status, or install an uploaded .env file (--from)")
    p.add_argument("--from", dest="source", metavar="PATH",
                   help="env file to install as ~/.comeet-tool/.env (or COMEET_ENV_FILE)")
    p.add_argument("--force", action="store_true", help="replace an existing env file with different values")
    p.add_argument("--no-verify", action="store_true", help="skip the connectivity check after saving")
    p.set_defaults(func=cmd_setup)

    p = res.add_parser("selftest", parents=[common], help="offline self-checks (no network)")
    p.set_defaults(func=cmd_selftest)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if getattr(args, "max_items", None) == 0:
        args.max_items = None
    try:
        rc = args.func(args)
    except ComeetError as e:
        print("Error: {}".format(e), file=sys.stderr)
        return EXIT_ERROR
    except (OSError, ValueError) as e:
        print("Error: {}".format(e), file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK if rc is None else rc


if __name__ == "__main__":
    sys.exit(main())
