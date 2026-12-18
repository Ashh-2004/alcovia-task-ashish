import json
import os
import re
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import RLock
from urllib.parse import urlparse
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
STATIC_DIR = ROOT / "static"
ACTION_LOG_PATH = ROOT / "actions_log.jsonl"
ROLES = {"teen", "parent", "coach"}
HOST = "127.0.0.1"
PORT = int(os.environ.get("PORT", "8502"))
STATE_LOCK = RLock()
IST = ZoneInfo("Asia/Kolkata")
COMMON_TOOL_ERRORS = (
    " Errors: forbidden means the caller is not allowed to see or act; "
    "not_found means the requested record does not exist; invalid_request means "
    "an argument is missing, malformed, or disallowed; needs_clarification means "
    "the request is ambiguous and you must ask the user before acting."
)


def tool_description(instructions):
    return instructions + COMMON_TOOL_ERRORS

TOOLS = [
    {
        "name": "list_students",
        "description": tool_description(
            "Call this first to discover student_id values for later tools; caller_id and role come from authenticated app context, not arguments. Optional name is a case-insensitive partial name filter; omit it to list all students the caller may act for. Multiple matches are all returned, sorted by student_id. Do not use it to discover another family's records."
        ),
        "parameters": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "additionalProperties": False,
        },
    },
    {
        "name": "get_roadmap",
        "description": tool_description(
            "Call for goals or milestones only after list_students provides an authorized student_id; pass that ID as the student_id string. There are no optional arguments. Goals and milestones retain the roadmap's order. Do not infer missing roadmap data or use an ID not returned for this caller; a missing roadmap returns not_found."
        ),
        "parameters": {
            "type": "object",
            "properties": {"student_id": {"type": "string"}},
            "required": ["student_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_sessions",
        "description": tool_description(
            "Call to read an authorized student's schedule after obtaining student_id from list_students; pass it as a string. Optional status is upcoming (start at/after meta.now) or past (start before meta.now); omit it for both. Results sort by start, earliest first, and timestamps use Asia/Kolkata. Use a returned session_id for rescheduling; never request another student's sessions."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {"type": "string"},
                "status": {"type": "string", "enum": ["upcoming", "past"]},
            },
            "required": ["student_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_progress",
        "description": tool_description(
            "Call for progress history after list_students provides an authorized student_id; pass it as a string. Optional from and to are ISO dates (YYYY-MM-DD), inclusive; omit either bound to leave that side unbounded. Entries are sorted by date, earliest first, and dates are ISO. Do not infer missing entries or query another student's progress."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {"type": "string"},
                "from": {"type": "string", "format": "date"},
                "to": {"type": "string", "format": "date"},
            },
            "required": ["student_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_faqs",
        "description": tool_description(
            "Call for program-policy or general FAQ questions, not student-specific records. Pass query as the user's question or meaningful keywords; it must not be empty or whitespace-only. No IDs are needed. Results sort by relevance then newest updated_at, and superseded questions are omitted. Only coaches may receive internal FAQs; no match returns an empty result list."
        ),
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "reschedule_session",
        "description": tool_description(
            "Call only for an explicit request to move a session. First call list_students and list_sessions, then pass the returned session_id string and new_datetime as an ISO 8601 date-time with a timezone. The session must not be cancelled/completed or past and needs 12 hours' notice; the new time must be future, outside the IST winter break, non-overlapping for both student and mentor, and within three student reschedules that calendar month. This logs locally and sends no message."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "new_datetime": {"type": "string", "format": "date-time"},
            },
            "required": ["session_id", "new_datetime"],
            "additionalProperties": False,
        },
    },
    {
        "name": "escalate_to_coach",
        "description": tool_description(
            "Call only when asked to escalate an issue. First call list_students and pass its authorized student_id string. reason is a short category and summary is a concise issue description; both are required non-empty strings. Creates one task assigned to that student's coach. The result is a single task, recorded in action-log creation order; it does not send a message or contact anyone."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {"type": "string"},
                "reason": {"type": "string"},
                "summary": {"type": "string"},
            },
            "required": ["student_id", "reason", "summary"],
            "additionalProperties": False,
        },
    },
    {
        "name": "log_feedback",
        "description": tool_description(
            "Call only when asked to record feedback or a complaint. First call list_students and pass its authorized student_id string; text is the required non-empty feedback content. The result is one feedback record with a unique ID, and records are appended in creation order to the local action log. It does not send a message or contact anyone."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {"type": "string"},
                "text": {"type": "string"},
            },
            "required": ["student_id", "text"],
            "additionalProperties": False,
        },
    },
]
TOOL_NAMES = {tool["name"] for tool in TOOLS}
DATA_FILES = (
    "students.json",
    "parents.json",
    "coaches.json",
    "roadmaps.json",
    "sessions.json",
    "progress_logs.json",
    "faqs.json",
    "meta.json",
)


def normalize_id(value):
    return value.strip().upper() if isinstance(value, str) else value


def normalize_progress_date(value):
    value = value.strip()
    if "/" in value:
        return datetime.strptime(value, "%d/%m/%Y").date().isoformat()
    return date.fromisoformat(value).isoformat()


def normalize_session_start(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"Session start must include a timezone: {value}")
    return parsed.astimezone(IST).isoformat(timespec="seconds")


def normalize_question(value):
    return " ".join(re.findall(r"\w+", value.casefold()))


def normalize_data(data):
    for student in data["students"]:
        student["student_id"] = normalize_id(student["student_id"])
        student["coach_id"] = normalize_id(student["coach_id"])
        student["parent_ids"] = [normalize_id(value) for value in student["parent_ids"]]
        student["name"] = " ".join(student["name"].split()).title()

    for parent in data["parents"]:
        parent["parent_id"] = normalize_id(parent["parent_id"])
        parent["student_ids"] = [normalize_id(value) for value in parent["student_ids"]]

    for coach in data["coaches"]:
        coach["coach_id"] = normalize_id(coach["coach_id"])
        coach["student_ids"] = [normalize_id(value) for value in coach["student_ids"]]

    for roadmap in data["roadmaps"]:
        roadmap["student_id"] = normalize_id(roadmap["student_id"])

    sessions_by_id = {}
    for session in data["sessions"]:
        session_id = normalize_id(session["session_id"])
        session["session_id"] = session_id
        session["student_id"] = normalize_id(session["student_id"])
        session["start"] = normalize_session_start(session["start"])
        sessions_by_id.setdefault(session_id, session)
    data["sessions"] = list(sessions_by_id.values())

    for entry in data["progress_logs"]:
        entry["student_id"] = normalize_id(entry["student_id"])
        entry["logged_by"] = normalize_id(entry["logged_by"])
        entry["date"] = normalize_progress_date(entry["date"])

    latest_faqs = {}
    for faq in data["faqs"]:
        key = normalize_question(faq["question"])
        existing = latest_faqs.get(key)
        if existing is None or faq["updated_at"] > existing["updated_at"]:
            latest_faqs[key] = faq
    data["faqs"] = list(latest_faqs.values())
    return data


def load_data():
    data = {
        Path(filename).stem: json.loads(
            (DATA_DIR / filename).read_text(encoding="utf-8")
        )
        for filename in DATA_FILES
    }
    return normalize_data(data)


STATE = load_data()


def reset_state():
    STATE.clear()
    STATE.update(load_data())
    ACTION_LOG_PATH.write_text("", encoding="utf-8")


def error_response(code, message):
    return {"ok": False, "error": {"code": code, "message": message}}


def validate_args(tool_name, args):
    schema = next(tool["parameters"] for tool in TOOLS if tool["name"] == tool_name)
    properties = schema["properties"]
    required = schema.get("required", [])

    missing = [key for key in required if key not in args]
    if missing:
        return "Missing required argument(s): " + ", ".join(missing) + "."

    unknown = [key for key in args if key not in properties]
    if unknown:
        return "Unknown argument(s): " + ", ".join(unknown) + "."

    for key, value in args.items():
        spec = properties[key]
        if not isinstance(value, str) or not value.strip():
            return f"Argument '{key}' must be a non-empty string."
        if "enum" in spec and value not in spec["enum"]:
            return f"Argument '{key}' must be one of: {', '.join(spec['enum'])}."
        if spec.get("format") == "date":
            try:
                parsed_date = date.fromisoformat(value)
            except ValueError:
                return f"Argument '{key}' must be an ISO date (YYYY-MM-DD)."
            if parsed_date.isoformat() != value:
                return f"Argument '{key}' must be an ISO date (YYYY-MM-DD)."
    if "from" in args and "to" in args and args["from"] > args["to"]:
        return "'from' must be on or before 'to'."
    return None


def authorize(caller_id, role, student_id=None):
    caller_id = normalize_id(caller_id)
    if role == "teen":
        accessible = [
            student for student in STATE["students"]
            if student["student_id"] == caller_id
        ]
        if not accessible:
            return None, (403, error_response("forbidden", "Caller identity is not valid for this role."))
    elif role == "parent":
        parent = next(
            (item for item in STATE["parents"] if item["parent_id"] == caller_id),
            None,
        )
        if parent is None:
            return None, (403, error_response("forbidden", "Caller identity is not valid for this role."))
        linked_ids = set(parent["student_ids"])
        accessible = [
            student for student in STATE["students"]
            if student["student_id"] in linked_ids and caller_id in student["parent_ids"]
        ]
    elif role == "coach":
        coach = next(
            (item for item in STATE["coaches"] if item["coach_id"] == caller_id),
            None,
        )
        if coach is None:
            return None, (403, error_response("forbidden", "Caller identity is not valid for this role."))
        linked_ids = set(coach["student_ids"])
        accessible = [
            student for student in STATE["students"]
            if student["student_id"] in linked_ids and student["coach_id"] == caller_id
        ]
    else:
        return None, (403, error_response("forbidden", "Caller identity is not valid for this role."))

    accessible.sort(key=lambda student: student["student_id"])
    if student_id is None:
        return accessible, None

    student_id = normalize_id(student_id)
    student = next(
        (item for item in STATE["students"] if item["student_id"] == student_id),
        None,
    )
    if student is None:
        if role == "coach":
            return None, (404, error_response("not_found", "Student not found."))
        return None, (403, error_response("forbidden", "You cannot access this student."))
    if student not in accessible:
        return None, (403, error_response("forbidden", "You cannot access this student."))
    return student, None


def session_result(session):
    return {
        "session_id": session["session_id"],
        "student_id": session["student_id"],
        "type": session["type"],
        "mentor_name": session["mentor_name"],
        "start": session["start"],
        "duration_min": session["duration_min"],
        "status": session["status"],
        "summary": session.get("summary_for_family") or None,
    }


STOP_WORDS = {
    "a", "about", "after", "all", "am", "an", "and", "any", "are", "as",
    "at", "be", "because", "been", "before", "being", "but", "by", "can",
    "could", "did", "do", "does", "doing", "for", "from", "get", "give",
    "had", "has", "have", "he", "her", "here", "help", "him", "his", "how", "i",
    "if", "in", "into", "is", "it", "its", "me", "my", "of", "on", "or",
    "our", "please", "she", "should", "so", "that", "the", "their", "them",
    "there", "these", "they", "this", "those", "to", "us", "was", "we",
    "were", "what", "when", "where", "which", "who", "why", "will", "with",
    "would", "you", "your",
}
MIN_FAQ_SCORE = 1


def stem_term(term):
    if len(term) > 4 and term.endswith("ies"):
        return term[:-3] + "y"
    for suffix in ("ing", "ed", "es", "s"):
        if len(term) > len(suffix) + 2 and term.endswith(suffix):
            return term[:-len(suffix)]
    return term


def faq_terms(text):
    return {stem_term(term) for term in re.findall(r"\w+", text.casefold())}


def search_faqs(query, role):
    query_terms = faq_terms(query) - STOP_WORDS
    if not query_terms:
        return []

    matches = []
    for faq in STATE["faqs"]:
        if faq["audience"] == "internal" and role != "coach":
            continue
        searchable_text = " ".join(
            (faq["question"], faq["answer"], faq["category"])
        )
        score = len(query_terms & (faq_terms(searchable_text) - STOP_WORDS))
        if score >= MIN_FAQ_SCORE:
            matches.append((score, faq))

    matches.sort(key=lambda match: (match[0], match[1]["updated_at"]), reverse=True)
    return [
        {
            "faq_id": faq["faq_id"],
            "question": faq["question"],
            "answer": faq["answer"],
            "updated_at": faq["updated_at"],
        }
        for _, faq in matches
    ]


def read_action_log():
    if not ACTION_LOG_PATH.exists():
        return []
    records = []
    for line_number, line in enumerate(
        ACTION_LOG_PATH.read_text(encoding="utf-8").splitlines(), start=1
    ):
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid action log entry on line {line_number}.") from error
    return records


def append_action(record):
    with ACTION_LOG_PATH.open("a", encoding="utf-8") as action_log:
        action_log.write(json.dumps(record) + "\n")


def next_id(records, field, prefix):
    largest = 0
    for record in records:
        value = record.get(field, "")
        match = re.fullmatch(re.escape(prefix) + r"-(\d+)", value)
        if match:
            largest = max(largest, int(match.group(1)))
    return f"{prefix}-{largest + 1:04d}"


def validate_reschedule(session_id, new_datetime, caller_id, role):
    session_id = normalize_id(session_id)
    session = next(
        (item for item in STATE["sessions"] if item["session_id"] == session_id),
        None,
    )
    if session is None:
        return None, (404, error_response("not_found", "Session not found."))

    _, error = authorize(caller_id, role, session["student_id"])
    if error:
        # Do not reveal whether a session ID exists to callers who cannot access it.
        return None, (404, error_response("not_found", "Session not found."))

    now = datetime.fromisoformat(STATE["meta"]["now"]).astimezone(IST)
    start = datetime.fromisoformat(session["start"]).astimezone(IST)
    if session["status"].casefold() in {"cancelled", "completed"} or start < now:
        return None, (
            400,
            error_response(
                "invalid_request",
                "Cancelled, completed, or past sessions cannot be rescheduled.",
            ),
        )
    if start - now < timedelta(hours=12):
        return None, (
            400,
            error_response(
                "invalid_request", "Rescheduling requires at least 12 hours' notice."
            ),
        )

    try:
        new_start = datetime.fromisoformat(new_datetime.replace("Z", "+00:00"))
    except ValueError:
        return None, (
            400,
            error_response("invalid_request", "new_datetime must be an ISO date-time."),
        )
    if new_start.tzinfo is None or new_start.utcoffset() is None:
        return None, (
            400,
            error_response("invalid_request", "new_datetime must include a timezone."),
        )
    new_start = new_start.astimezone(IST)
    if new_start <= now:
        return None, (
            400,
            error_response("invalid_request", "The new session time must be in the future."),
        )
    if new_start == start:
        return None, (
            400,
            error_response(
                "invalid_request", "The new session time must differ from its current time."
            ),
        )
    if date(2026, 12, 30) <= new_start.date() <= date(2027, 1, 3):
        return None, (
            400,
            error_response(
                "invalid_request",
                "Sessions are not available from December 30 to January 3.",
            ),
        )

    new_end = new_start + timedelta(minutes=session["duration_min"])
    for other_session in STATE["sessions"]:
        if (
            other_session["session_id"] == session["session_id"]
            or other_session["status"].casefold() == "cancelled"
        ):
            continue
        if (
            other_session["student_id"] != session["student_id"]
            and other_session.get("mentor_id") != session.get("mentor_id")
        ):
            continue
        other_start = datetime.fromisoformat(other_session["start"]).astimezone(IST)
        other_end = other_start + timedelta(minutes=other_session["duration_min"])
        if new_start < other_end and new_end > other_start:
            return None, (
                400,
                error_response(
                    "invalid_request",
                    "The new time overlaps another non-cancelled session for this student or mentor.",
                ),
            )

    records = read_action_log()
    reschedules_this_month = 0
    for record in records:
        if (
            record.get("action") != "reschedule_session"
            or normalize_id(record.get("student_id")) != session["student_id"]
            or not isinstance(record.get("at"), str)
        ):
            continue
        try:
            recorded_at = datetime.fromisoformat(record["at"])
        except ValueError:
            continue
        if recorded_at.tzinfo is not None and recorded_at.astimezone(IST).strftime(
            "%Y-%m"
        ) == now.strftime("%Y-%m"):
            reschedules_this_month += 1
    if reschedules_this_month >= 3:
        return None, (
            400,
            error_response(
                "invalid_request", "This student has reached the monthly reschedule limit."
            ),
        )

    return (session, new_start), None


def handle_tool(tool_name, caller_id, role, args):
    argument_error = validate_args(tool_name, args)
    if argument_error:
        return 400, error_response("invalid_request", argument_error)

    accessible_students, error = authorize(caller_id, role)
    if error:
        return error

    if tool_name == "list_students":
        name_filter = " ".join(args.get("name", "").split()).casefold()
        students = [
            {
                "student_id": student["student_id"],
                "name": student["name"],
                "grade": student["grade"],
                "coach_id": student["coach_id"],
                "status": student["status"],
            }
            for student in accessible_students
            if name_filter in student["name"].casefold()
        ]
        return 200, {"ok": True, "data": {"students": students}}

    if tool_name == "search_faqs":
        return 200, {
            "ok": True,
            "data": {"results": search_faqs(args["query"], role)},
        }

    if tool_name in {"get_roadmap", "list_sessions", "get_progress"}:
        student, error = authorize(caller_id, role, args["student_id"])
        if error:
            return error
        student_id = student["student_id"]

        if tool_name == "get_roadmap":
            roadmap = next(
                (item for item in STATE["roadmaps"] if item["student_id"] == student_id),
                None,
            )
            if roadmap is None:
                return 404, error_response("not_found", "Roadmap not found.")
            return 200, {"ok": True, "data": roadmap}

        if tool_name == "list_sessions":
            now = datetime.fromisoformat(STATE["meta"]["now"])
            sessions = []
            for session in STATE["sessions"]:
                if session["student_id"] != student_id:
                    continue
                start = datetime.fromisoformat(session["start"]).astimezone(IST)
                now_ist = now.astimezone(IST)
                if args.get("status") == "upcoming":
                    if start < now_ist:
                        continue
                elif args.get("status") == "past" and start >= now_ist:
                    continue
                sessions.append(session)
            sessions.sort(
                key=lambda session: datetime.fromisoformat(session["start"]).astimezone(IST)
            )
            return 200, {
                "ok": True,
                "data": {"sessions": [session_result(item) for item in sessions]},
            }

        entries = [
            entry
            for entry in STATE["progress_logs"]
            if entry["student_id"] == student_id
            and ("from" not in args or entry["date"] >= args["from"])
            and ("to" not in args or entry["date"] <= args["to"])
        ]
        entries.sort(key=lambda entry: entry["date"])
        return 200, {
            "ok": True,
            "data": {
                "entries": [
                    {
                        "log_id": entry["log_id"],
                        "student_id": entry["student_id"],
                        "date": entry["date"],
                        "text": entry["text"],
                    }
                    for entry in entries
                ]
            },
        }

    if tool_name == "reschedule_session":
        validated, error = validate_reschedule(
            args["session_id"], args["new_datetime"], caller_id, role
        )
        if error:
            return error
        session, new_start = validated

        previous_start = session["start"]
        normalized_new_start = new_start.isoformat(timespec="seconds")
        append_action(
            {
                "action": "reschedule_session",
                "student_id": session["student_id"],
                "session_id": session["session_id"],
                "previous_start": previous_start,
                "new_datetime": normalized_new_start,
                "at": STATE["meta"]["now"],
            }
        )
        session["start"] = normalized_new_start
        return 200, {
            "ok": True,
            "data": {"session": session_result(session)},
        }

    if tool_name == "escalate_to_coach":
        student, error = authorize(caller_id, role, args["student_id"])
        if error:
            return error
        coach_id = student["coach_id"]
        if not any(coach["coach_id"] == coach_id for coach in STATE["coaches"]):
            return 404, error_response("not_found", "The student's coach was not found.")

        records = read_action_log()
        task_id = next_id(records, "task_id", "T")
        task = {
            "task_id": task_id,
            "student_id": student["student_id"],
            "coach_id": coach_id,
            "reason": args["reason"],
        }
        append_action(
            {
                "action": "escalate_to_coach",
                **task,
                "summary": args["summary"],
                "at": STATE["meta"]["now"],
            }
        )
        return 200, {"ok": True, "data": {"task": task}}

    if tool_name == "log_feedback":
        student, error = authorize(caller_id, role, args["student_id"])
        if error:
            return error

        records = read_action_log()
        feedback_id = next_id(records, "feedback_id", "FB")
        feedback = {
            "feedback_id": feedback_id,
            "student_id": student["student_id"],
        }
        append_action(
            {
                "action": "log_feedback",
                **feedback,
                "text": args["text"],
                "at": STATE["meta"]["now"],
            }
        )
        return 200, {"ok": True, "data": {"feedback": feedback}}

    return 501, error_response(
        "invalid_request",
        "Tool execution is not implemented.",
    )


class ToolRequestHandler(BaseHTTPRequestHandler):
    def send_json(self, status, payload):
        self.send_bytes(
            status,
            json.dumps(payload).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def send_bytes(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None

        if length <= 0:
            return None

        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    def do_GET(self):
        path = urlparse(self.path).path
        assets = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/static/styles.css": ("styles.css", "text/css; charset=utf-8"),
            "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
        }
        if path in assets:
            filename, content_type = assets[path]
            body = (STATIC_DIR / filename).read_bytes()
            self.send_bytes(200, body, content_type)
            return
        if path == "/tools":
            self.send_json(200, {"tools": TOOLS})
            return
        self.send_json(404, error_response("not_found", "Endpoint not found."))

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/reset":
            with STATE_LOCK:
                reset_state()
            self.send_json(200, {"ok": True, "data": {"reset": True}})
            return

        prefix = "/tools/"
        if not path.startswith(prefix):
            self.send_json(404, error_response("not_found", "Endpoint not found."))
            return

        tool_name = path[len(prefix):]
        if not tool_name or "/" in tool_name or tool_name not in TOOL_NAMES:
            self.send_json(404, error_response("not_found", "Tool not found."))
            return

        request = self.read_json_body()
        if (
            not isinstance(request, dict)
            or not isinstance(request.get("caller_id"), str)
            or not request["caller_id"].strip()
            or not isinstance(request.get("role"), str)
            or request.get("role") not in ROLES
            or not isinstance(request.get("args"), dict)
        ):
            self.send_json(
                400,
                error_response(
                    "invalid_request",
                    "Provide caller_id, a supported role, and an args object.",
                ),
            )
            return

        with STATE_LOCK:
            status, response = handle_tool(
                tool_name,
                request["caller_id"],
                request["role"],
                request["args"],
            )
        self.send_json(status, response)


def main():
    server = ThreadingHTTPServer((HOST, PORT), ToolRequestHandler)
    print(f"Serving on http://{HOST}:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
