# Alcovia Assistant Tool Service

Python 3.9+; standard library only (no runtime dependencies). The supplied JSON
records are synthetic and remain unchanged.

## Run and test

- Start the service (no external packages needed): `python app.py` (`http://127.0.0.1:8502`; set `PORT` to override).
- Install test dependency (if `pytest` is not already installed): `pip install -r requirements.txt`.
- Run the test suite: `python -m pytest -q`.

## API

`POST /tools/<tool_name>` accepts `{"caller_id":"P007","role":"parent","args":{...}}`
and returns `{"ok":true,"data":{...}}` or
`{"ok":false,"error":{"code":"...","message":"..."}}`.
For this take-home, `caller_id` and `role` stand in for the authenticated app
identity; the service assumes a trusted caller supplies them. Roles are `teen`,
`parent`, and `coach`.

| Tool | Arguments | Purpose |
|---|---|---|
| `list_students` | `name` (optional) | List accessible students; partial name filter |
| `get_roadmap` | `student_id` | Read goals and milestones |
| `list_sessions` | `student_id`, `status` (optional) | Read sessions; status is `upcoming` or `past` |
| `get_progress` | `student_id`, `from`/`to` (optional ISO dates) | Read inclusive date range |
| `search_faqs` | `query` | Find relevant program FAQs |
| `reschedule_session` | `session_id`, timezone-aware `new_datetime` | Move an allowed session |
| `escalate_to_coach` | `student_id`, `reason`, `summary` | Log a coach task |
| `log_feedback` | `student_id`, `text` | Log feedback or a complaint |

`GET /tools` publishes model-facing descriptions and argument schemas.
`POST /reset` reloads source data and clears `actions_log.jsonl`.
Errors use `forbidden` (not allowed), `not_found` (nonexistent record),
`invalid_request` (missing, malformed, or disallowed input), and
`needs_clarification` (ambiguous request). To prevent ID enumeration, all
callers (including coaches) receive `forbidden` for both unknown and
inaccessible `session_id` lookups; for `student_id` lookups, teens and parents
receive `forbidden` for both unknown and inaccessible IDs, while coaches receive
`not_found` for nonexistent `student_id`s and `forbidden` for unassigned
students.

## Data findings

- On load/reset, student/session IDs and student/parent/coach references are
  trimmed/uppercased, student names are trimmed/title-cased, timestamps convert
  to Asia/Kolkata, and duplicate S057 is kept once. L010's `st003` belongs to
  ST003; S007/S008 use UTC; S006 is stored as `scheduled` despite being past.
- L006/L023/L042 use slash-formatted dates. Duplicate FAQ questions conflict:
  F017 supersedes F002 and F018 supersedes F003. Internal FAQs are coach-only.
- S010 contains prompt-injection text and S012 a sensitive internal note;
  neither is returned. ST015 has no roadmap. ST013 is paused.

## Assumptions and decisions

- `meta.json` supplies the fixed clock for this assignment. Slash dates are
  day-first because L006 cannot be month-first and the other logs are from
  October-December 2026. For duplicate FAQs, newest `updated_at` is current.
- Parent/coach access requires matching links on both sides; teens access only
  themselves. Missing data is not inferred. Session timing is determined by
  start versus `meta.now`, not the stored status. Progress bounds are inclusive
  and results are sorted earliest first. FAQ search weights question matches
  above body matches and returns an empty list instead of guessing.
- The winter break is inclusive (2026-12-30 through 2027-01-03). Rescheduling
  requires 12 hours' notice, at most three changes per student per calendar
  month, and no overlap with another non-cancelled session for that student or
  mentor. Teens may reschedule their own sessions; paused students may escalate.
- Actions are logged locally to `actions_log.jsonl` and send no messages.
  Reschedules update in-memory state, so a restart or `POST /reset` reloads the
  source data.