# Alcovia Assistant Tool Service

Python 3.9+; standard library only. The supplied JSON records are synthetic and
remain unchanged.

## Run and test

- Start the service: `python app.py` (`http://127.0.0.1:8502`; set `PORT` to override).
- Run the offline suite: `python -m pytest tests/test_app.py tests/test_service_pytest.py -q`.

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
`POST /reset` (local/test use) reloads source data and clears `actions_log.jsonl`.
Errors use `forbidden` (not allowed), `not_found` (no accessible record),
`invalid_request` (missing, malformed, or disallowed input), and
`needs_clarification` (ambiguous request). Student-ID lookups return
`forbidden` for unknown or inaccessible IDs for teens/parents; coaches receive
`not_found` only for nonexistent IDs. Reschedule requests return the same
`not_found` response for an inaccessible session and an unknown session ID.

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
  and results are sorted earliest first. FAQ search requires meaningful
  keyword matches; it returns no results instead of guessing.
- The winter break is inclusive (2026-12-30 through 2027-01-03). Rescheduling
  requires 12 hours' notice, at most three changes per student per calendar
  month, and no overlap with another non-cancelled session for that student or
  mentor. Teens may reschedule their own sessions; paused students may escalate.
- Request `caller_id`/`role` represent trusted authenticated app context; this
  take-home service does not authenticate callers itself. Actions are logged
  locally and send no messages. Reschedules update in-memory state, so a restart
  reloads the source data; no external calendar is connected.
