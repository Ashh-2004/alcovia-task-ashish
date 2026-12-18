# Alcovia Assistant Tool Service

Python 3, standard library only.

## Run and test

No dependencies beyond Python 3's standard library are required.

1. Start the API server (single command):
   `python app.py` (listens on `http://127.0.0.1:8502`, or set `PORT` to override)
2. Run the unit & integration test suite (single command, no running server needed):
   `python -m pytest tests/test_app.py tests/test_service_pytest.py -q`

The service implements `GET /tools`, `POST /tools/<tool_name>`, and
`POST /reset`. Action calls are logged to `actions_log.jsonl`; reset reloads
the source JSON files and clears that log.

## Data findings and decisions

- Data is normalized on load and reset: IDs are stripped/uppercased, names are
  trimmed/title-cased, slash dates are day-first, timestamps are converted to
  Asia/Kolkata, and duplicate session S057 is kept once. L010's lowercase
  `st003` therefore belongs to ST003. L006/L023/L042 use DD/MM/YYYY; this is
  day-first because L006 cannot be month-first and the other logs are
  October-December 2026.
- S007/S008 use UTC timestamps and are displayed in +05:30. S006 is stored as
  scheduled despite being in the past, so temporal classification uses
  `meta.json`'s `now` rather than the stored status. Progress bounds are
  inclusive and entries sort earliest first.
- Duplicate FAQ questions are resolved using newest `updated_at` (F017 over
  F002; F018 over F003). Internal FAQs are visible only to coaches. Search
  requires a meaningful keyword match; it returns no results rather than
  guessing. Session responses never include `internal_note`, including the
  prompt-injection text in S010 or sensitive note in S012.
- Teens may act on and reschedule their own sessions. Parents may access
  linked students and coaches their assigned students, with both sides of each
  relationship checked. Unknown student IDs for parents/teens return
  `forbidden`, like inaccessible IDs; coaches receive `not_found` only when an
  ID does not exist.
- ST015 has no roadmap, so `get_roadmap` returns `not_found`. Paused student
  ST013 may still escalate to their coach. Rescheduling requires 12 hours'
  notice, allows at most three reschedules per student per calendar month, and
  rejects overlaps with any non-cancelled session for the student or mentor.
  The winter break is December 30, 2026-January 3, 2027, inclusive.
