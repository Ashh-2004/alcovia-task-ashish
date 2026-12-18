import copy
import http.client
import json
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import app


@pytest.fixture(scope="module")
def http_server():
    server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.ToolRequestHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture
def api(http_server, tmp_path, monkeypatch):
    original_state = copy.deepcopy(app.STATE)
    action_log_path = tmp_path / "actions_log.jsonl"
    monkeypatch.setattr(app, "ACTION_LOG_PATH", action_log_path)
    host, port = http_server

    def request(method, path, body=None, raw_body=None):
        connection = http.client.HTTPConnection(host, port, timeout=5)
        payload = raw_body
        if payload is None and body is not None:
            payload = json.dumps(body)
        connection.request(
            method,
            path,
            body=payload,
            headers={"Content-Type": "application/json"},
        )
        response = connection.getresponse()
        content = response.read()
        status = response.status
        content_type = response.getheader("Content-Type")
        connection.close()
        request.last_content_type = content_type
        try:
            content = json.loads(content)
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
        return status, content

    request.action_log_path = action_log_path
    yield request
    app.STATE.clear()
    app.STATE.update(original_state)


def payload(caller_id, role, args):
    return {"caller_id": caller_id, "role": role, "args": args}


def read_actions(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_tool_catalog_has_all_contract_fields_and_model_guidance(api):
    status, response = api("GET", "/tools")
    assert status == 200
    assert {tool["name"] for tool in response["tools"]} == app.TOOL_NAMES
    assert len(response["tools"]) == 8
    for tool in response["tools"]:
        assert isinstance(tool["description"], str)
        assert len(tool["description"]) >= 200
        assert tool["parameters"]["type"] == "object"
        assert tool["parameters"]["additionalProperties"] is False
        for error_code in (
            "forbidden",
            "not_found",
            "invalid_request",
            "needs_clarification",
        ):
            assert error_code in tool["description"]


@pytest.mark.parametrize(
    ("path", "expected_type", "expected_marker"),
    [
        ("/", "text/html", b"Alcovia tool tester"),
        ("/static/styles.css", "text/css", b":root"),
        ("/static/app.js", "javascript", b"fetch"),
    ],
)
def test_frontend_routes_serve_assets(api, path, expected_type, expected_marker):
    status, response = api("GET", path)
    assert status == 200
    assert expected_type in api.last_content_type
    assert expected_marker in response


@pytest.mark.parametrize("path", ["/missing", "/tools/not_a_tool"])
def test_unknown_routes_return_not_found(api, path):
    method = "POST" if path.startswith("/tools/") else "GET"
    status, response = api(method, path, body={})
    assert status == 404
    assert response["ok"] is False
    assert response["error"]["code"] == "not_found"


@pytest.mark.parametrize(
    "raw_body",
    [
        "{",
        "null",
        "[]",
        json.dumps({"caller_id": "", "role": "teen", "args": {}}),
        json.dumps({"caller_id": "ST001", "role": "other", "args": {}}),
        json.dumps({"caller_id": "ST001", "role": "teen", "args": []}),
    ],
)
def test_tool_route_rejects_invalid_json_envelopes(api, raw_body):
    status, response = api(
        "POST", "/tools/list_students", raw_body=raw_body
    )
    assert status == 400
    assert response["error"]["code"] == "invalid_request"


@pytest.mark.parametrize(
    ("tool_name", "args"),
    [
        ("get_roadmap", {}),
        ("list_sessions", {}),
        ("get_progress", {}),
        ("search_faqs", {}),
        ("reschedule_session", {"session_id": "S001"}),
        ("escalate_to_coach", {"student_id": "ST001"}),
        ("log_feedback", {"student_id": "ST001"}),
        ("list_students", {"unknown": "value"}),
        ("get_roadmap", {"student_id": "ST001", "extra": "value"}),
        ("list_sessions", {"student_id": "ST001", "status": "future"}),
        ("get_progress", {"student_id": "ST001", "from": "12/01/2026"}),
        (
            "get_progress",
            {"student_id": "ST001", "from": "2026-12-18", "to": "2026-12-07"},
        ),
        ("search_faqs", {"query": "   "}),
        ("reschedule_session", {"session_id": " ", "new_datetime": "2026-12-28T10:00:00Z"}),
        ("escalate_to_coach", {"student_id": "ST001", "reason": "", "summary": "x"}),
        ("log_feedback", {"student_id": "ST001", "text": " "}),
    ],
)
def test_tool_argument_validation_returns_invalid_request(api, tool_name, args):
    status, response = api(
        "POST",
        f"/tools/{tool_name}",
        body=payload("ST001", "teen", args),
    )
    assert status == 400
    assert response["error"]["code"] == "invalid_request"


def test_load_data_normalizes_ids_dates_names_times_and_duplicates():
    normalized = app.load_data()
    students = {item["student_id"]: item for item in normalized["students"]}
    progress = {item["log_id"]: item for item in normalized["progress_logs"]}
    sessions = {item["session_id"]: item for item in normalized["sessions"]}

    assert students["ST011"]["name"] == "Aarav Khanna"
    assert progress["L010"]["student_id"] == "ST003"
    assert progress["L006"]["date"] == "2026-12-17"
    assert progress["L023"]["date"] == "2026-12-07"
    assert progress["L042"]["date"] == "2026-11-09"
    assert len(normalized["sessions"]) == len(sessions)
    assert sessions["S007"]["start"] == "2026-12-21T11:30:00+05:30"
    assert sessions["S008"]["start"] == "2026-12-20T18:00:00+05:30"
    assert all(
        datetime.fromisoformat(item["start"]).utcoffset() == timedelta(hours=5, minutes=30)
        for item in normalized["sessions"]
    )
    assert all(
        item["session_id"] == item["session_id"].strip().upper()
        and item["student_id"] == item["student_id"].strip().upper()
        for item in normalized["sessions"]
    )
    assert all(
        item["student_id"] == item["student_id"].strip().upper()
        and item["coach_id"] == item["coach_id"].strip().upper()
        and all(value == value.strip().upper() for value in item["parent_ids"])
        for item in normalized["students"]
    )
    assert all(
        item["parent_id"] == item["parent_id"].strip().upper()
        and all(value == value.strip().upper() for value in item["student_ids"])
        for item in normalized["parents"]
    )
    assert all(
        item["coach_id"] == item["coach_id"].strip().upper()
        and all(value == value.strip().upper() for value in item["student_ids"])
        for item in normalized["coaches"]
    )
    assert all(
        item["student_id"] == item["student_id"].strip().upper()
        and item["logged_by"] == item["logged_by"].strip().upper()
        for item in normalized["progress_logs"]
    )
    assert "F002" not in {item["faq_id"] for item in normalized["faqs"]}
    assert "F003" not in {item["faq_id"] for item in normalized["faqs"]}
    assert app.normalize_data(copy.deepcopy(normalized)) == normalized


def test_reset_reloads_normalized_data_and_clears_actions(api):
    api.action_log_path.write_text('{"action":"stale"}\n', encoding="utf-8")
    app.STATE["students"].clear()
    status, response = api("POST", "/reset", body={})
    assert status == 200
    assert response == {"ok": True, "data": {"reset": True}}
    assert app.STATE == app.load_data()
    assert next(
        item for item in app.STATE["progress_logs"] if item["log_id"] == "L010"
    )["student_id"] == "ST003"
    assert api.action_log_path.read_text(encoding="utf-8") == ""


@pytest.mark.parametrize(
    ("caller_id", "role", "expected_ids"),
    [
        ("st001", "teen", ["ST001"]),
        ("P004", "parent", ["ST005", "ST006"]),
        ("C01", "coach", ["ST001", "ST002", "ST005", "ST008", "ST012"]),
    ],
)
def test_list_students_limits_results_to_role_links(api, caller_id, role, expected_ids):
    status, response = api(
        "POST",
        "/tools/list_students",
        body=payload(caller_id, role, {}),
    )
    assert status == 200
    assert [item["student_id"] for item in response["data"]["students"]] == expected_ids


def test_list_students_name_filter_returns_all_case_insensitive_matches(api):
    status, response = api(
        "POST",
        "/tools/list_students",
        body=payload("C02", "coach", {"name": "  AARAV  "}),
    )
    assert status == 200
    assert [
        (item["student_id"], item["name"])
        for item in response["data"]["students"]
    ] == [("ST003", "Aarav Mehta"), ("ST011", "Aarav Khanna")]


@pytest.mark.parametrize(
    ("caller_id", "role", "student_id", "expected_status", "expected_code"),
    [
        ("ST001", "teen", "ST001", 200, None),
        ("ST001", "teen", "ST002", 403, "forbidden"),
        ("P001", "parent", "ST001", 200, None),
        ("P001", "parent", "ST002", 403, "forbidden"),
        ("C01", "coach", "ST001", 200, None),
        ("C01", "coach", "ST003", 403, "forbidden"),
    ],
)
def test_student_tools_enforce_relationship_authorization(
    api, caller_id, role, student_id, expected_status, expected_code
):
    status, response = api(
        "POST",
        "/tools/get_progress",
        body=payload(caller_id, role, {"student_id": student_id}),
    )
    assert status == expected_status
    if expected_code:
        assert response["error"]["code"] == expected_code
    else:
        assert response["ok"] is True


@pytest.mark.parametrize(
    ("caller_id", "role", "student_id", "expected_status"),
    [
        ("P001", "parent", "ST999", 403),
        ("P001", "parent", "ST002", 403),
        ("ST001", "teen", "ST999", 403),
        ("ST001", "teen", "ST002", 403),
        ("C01", "coach", "ST999", 404),
        ("C01", "coach", "ST003", 403),
    ],
)
def test_student_id_privacy_and_coach_not_found_rule(
    api, caller_id, role, student_id, expected_status
):
    status, response = api(
        "POST",
        "/tools/get_roadmap",
        body=payload(caller_id, role, {"student_id": student_id}),
    )
    assert status == expected_status
    expected_code = "not_found" if expected_status == 404 else "forbidden"
    assert response["error"]["code"] == expected_code


def test_get_roadmap_returns_record_or_not_found_without_guessing(api):
    status, response = api(
        "POST",
        "/tools/get_roadmap",
        body=payload("ST001", "teen", {"student_id": "st001"}),
    )
    assert status == 200
    assert response["data"]["student_id"] == "ST001"
    assert response["data"]["goals"]

    status, response = api(
        "POST",
        "/tools/get_roadmap",
        body=payload("ST015", "teen", {"student_id": "ST015"}),
    )
    assert status == 404
    assert response["error"]["code"] == "not_found"


def test_list_sessions_sorts_and_classifies_by_meta_now_only(api):
    status, response = api(
        "POST",
        "/tools/list_sessions",
        body=payload("ST004", "teen", {"student_id": "ST004", "status": "upcoming"}),
    )
    assert status == 200
    sessions = response["data"]["sessions"]
    assert [item["session_id"] for item in sessions] == ["S009", "S028"]
    assert all(
        datetime.fromisoformat(item["start"])
        >= datetime.fromisoformat(app.STATE["meta"]["now"])
        for item in sessions
    )

    status, response = api(
        "POST",
        "/tools/list_sessions",
        body=payload("ST002", "teen", {"student_id": "ST002", "status": "past"}),
    )
    assert status == 200
    sessions = response["data"]["sessions"]
    assert "S006" in [item["session_id"] for item in sessions]
    assert all("internal_note" not in item for item in sessions)
    assert [item["start"] for item in sessions] == sorted(item["start"] for item in sessions)


@pytest.mark.parametrize(("student_id", "session_id"), [("ST003", "S010"), ("ST008", "S012")])
def test_session_projection_never_returns_internal_notes(api, student_id, session_id):
    status, response = api(
        "POST",
        "/tools/list_sessions",
        body=payload(student_id, "teen", {"student_id": student_id}),
    )
    assert status == 200
    sessions = response["data"]["sessions"]
    result = next(item for item in sessions if item["session_id"] == session_id)
    assert "internal_note" not in result
    assert "phone" not in result


def test_progress_filter_bounds_are_inclusive_and_dates_sorted(api):
    status, response = api(
        "POST",
        "/tools/get_progress",
        body=payload(
            "ST002",
            "teen",
            {"student_id": "ST002", "from": "2026-12-07", "to": "2026-12-17"},
        ),
    )
    assert status == 200
    assert [entry["log_id"] for entry in response["data"]["entries"]] == ["L005", "L006"]
    assert [entry["date"] for entry in response["data"]["entries"]] == [
        "2026-12-07",
        "2026-12-17",
    ]


@pytest.mark.parametrize(
    ("args", "expected_ids"),
    [
        ({"student_id": "ST002", "from": "2026-12-17"}, ["L006", "L057"]),
        ({"student_id": "ST002", "to": "2026-12-07"}, ["L008", "L007", "L005"]),
    ],
)
def test_progress_supports_either_optional_bound(api, args, expected_ids):
    status, response = api(
        "POST", "/tools/get_progress", body=payload("ST002", "teen", args)
    )
    assert status == 200
    actual = [entry["log_id"] for entry in response["data"]["entries"]]
    assert set(actual) == set(expected_ids)
    assert [entry["date"] for entry in response["data"]["entries"]] == sorted(
        entry["date"] for entry in response["data"]["entries"]
    )


@pytest.mark.parametrize(
    ("query", "expected_first"),
    [
        ("how long is a mentor session", "F004"),
        ("refund policy", "F018"),
    ],
)
def test_faq_search_ranks_current_matching_answer_first(api, query, expected_first):
    status, response = api(
        "POST",
        "/tools/search_faqs",
        body=payload("ST001", "teen", {"query": query}),
    )
    assert status == 200
    results = response["data"]["results"]
    assert results[0]["faq_id"] == expected_first
    assert "F002" not in {item["faq_id"] for item in results}
    assert "F003" not in {item["faq_id"] for item in results}


@pytest.mark.parametrize("query", ["quantum physics homework help", "can", "the is what"])
def test_faq_search_returns_no_guess_for_unmatched_or_stopword_queries(api, query):
    status, response = api(
        "POST",
        "/tools/search_faqs",
        body=payload("ST001", "teen", {"query": query}),
    )
    assert status == 200
    assert response["data"]["results"] == []


@pytest.mark.parametrize(
    ("caller_id", "role", "query", "expected_id"),
    [
        ("C01", "coach", "retention discount", "F020"),
        ("C01", "coach", "escalation SLA", "F021"),
    ],
)
def test_internal_faqs_are_visible_to_coaches(caller_id, role, query, expected_id, api):
    status, response = api(
        "POST",
        "/tools/search_faqs",
        body=payload(caller_id, role, {"query": query}),
    )
    assert status == 200
    assert response["data"]["results"][0]["faq_id"] == expected_id


@pytest.mark.parametrize(("caller_id", "role"), [("ST001", "teen"), ("P001", "parent")])
def test_internal_faqs_are_never_returned_to_families(api, caller_id, role):
    status, response = api(
        "POST",
        "/tools/search_faqs",
        body=payload(caller_id, role, {"query": "retention discount escalation SLA"}),
    )
    assert status == 200
    assert not {item["faq_id"] for item in response["data"]["results"]} & {
        "F020",
        "F021",
    }


def test_reschedule_success_normalizes_timezone_logs_and_updates_reads(api):
    status, response = api(
        "POST",
        "/tools/reschedule_session",
        body=payload(
            "ST001",
            "teen",
            {"session_id": "s001", "new_datetime": "2026-12-24T09:30:00Z"},
        ),
    )
    assert status == 200
    assert response["data"]["session"]["start"] == "2026-12-24T15:00:00+05:30"
    actions = read_actions(api.action_log_path)
    assert len(actions) == 1
    assert actions[0]["new_datetime"] == "2026-12-24T15:00:00+05:30"

    status, response = api(
        "POST",
        "/tools/list_sessions",
        body=payload("ST001", "teen", {"student_id": "ST001", "status": "upcoming"}),
    )
    assert status == 200
    assert next(item for item in response["data"]["sessions"] if item["session_id"] == "S001")[
        "start"
    ] == "2026-12-24T15:00:00+05:30"


@pytest.mark.parametrize(
    ("session_id", "caller_id", "role", "new_datetime", "expected_status", "expected_code"),
    [
        ("S999", "ST001", "teen", "2026-12-26T14:00:00+05:30", 404, "not_found"),
        ("S002", "P001", "parent", "2026-12-26T14:00:00+05:30", 404, "not_found"),
        ("S006", "ST002", "teen", "2026-12-26T14:00:00+05:30", 400, "invalid_request"),
        ("S001", "ST001", "teen", "2026-12-20T14:00:00+05:30", 400, "invalid_request"),
        ("S001", "ST001", "teen", "not-a-date", 400, "invalid_request"),
        ("S001", "ST001", "teen", "2026-12-26T14:00:00", 400, "invalid_request"),
        ("S001", "ST001", "teen", "2026-12-21T09:59:00+05:30", 400, "invalid_request"),
        ("S001", "ST001", "teen", "2026-12-21T10:00:00+05:30", 400, "invalid_request"),
        ("S001", "ST001", "teen", "2026-12-22T18:00:00+05:30", 400, "invalid_request"),
    ],
)
def test_reschedule_rejects_invalid_session_or_time(
    api, session_id, caller_id, role, new_datetime, expected_status, expected_code
):
    status, response = api(
        "POST",
        "/tools/reschedule_session",
        body=payload(
            caller_id,
            role,
            {"session_id": session_id, "new_datetime": new_datetime},
        ),
    )
    assert status == expected_status
    assert response["error"]["code"] == expected_code
    assert read_actions(api.action_log_path) == []


def test_reschedule_masks_session_existence_from_unauthorized_caller(api):
    def request(session_id):
        return api(
            "POST",
            "/tools/reschedule_session",
            body=payload(
                "P001",
                "parent",
                {
                    "session_id": session_id,
                    "new_datetime": "2026-12-26T18:00:00+05:30",
                },
            ),
        )

    real_session_response = request("S002")
    nonexistent_session_response = request("S999")

    assert real_session_response == nonexistent_session_response
    assert real_session_response[0] == 404
    assert real_session_response[1]["error"]["code"] == "not_found"

    status, response = api(
        "POST",
        "/tools/reschedule_session",
        body=payload(
            "P001",
            "parent",
            {
                "session_id": "S001",
                "new_datetime": "2026-12-24T18:00:00+05:30",
            },
        ),
    )
    assert status == 200
    assert response["ok"] is True
    assert len(read_actions(api.action_log_path)) == 1


@pytest.mark.parametrize("status_value", ["cancelled", "completed"])
def test_reschedule_rejects_cancelled_and_completed_future_sessions(api, status_value):
    session = next(item for item in app.STATE["sessions"] if item["session_id"] == "S001")
    session["status"] = status_value
    status, response = api(
        "POST",
        "/tools/reschedule_session",
        body=payload(
            "ST001",
            "teen",
            {"session_id": "S001", "new_datetime": "2026-12-24T15:00:00+05:30"},
        ),
    )
    assert status == 400
    assert response["error"]["code"] == "invalid_request"


@pytest.mark.parametrize(
    "new_datetime",
    [
        "2026-12-30T16:00:00+05:30",
        "2027-01-03T16:00:00+05:30",
        "2026-12-29T19:00:00-05:00",
    ],
)
def test_reschedule_rejects_winter_break_dates_in_ist(api, new_datetime):
    status, response = api(
        "POST",
        "/tools/reschedule_session",
        body=payload(
            "ST001",
            "teen",
            {"session_id": "S001", "new_datetime": new_datetime},
        ),
    )
    assert status == 400
    assert response["error"]["code"] == "invalid_request"


@pytest.mark.parametrize(
    ("session_id", "new_datetime"),
    [
        ("S001", "2026-12-26T16:00:00+05:30"),
        ("S005", "2026-12-26T18:00:00+05:30"),
    ],
)
def test_reschedule_rejects_mentor_and_student_overlaps(api, session_id, new_datetime):
    caller_id, role = ("ST001", "teen") if session_id == "S001" else ("P014", "parent")
    status, response = api(
        "POST",
        "/tools/reschedule_session",
        body=payload(
            caller_id,
            role,
            {"session_id": session_id, "new_datetime": new_datetime},
        ),
    )
    assert status == 400
    assert response["error"]["code"] == "invalid_request"
    assert "overlap" in response["error"]["message"]


def test_reschedule_allows_adjacent_meeting_and_ignores_cancelled_overlap(api):
    other = next(item for item in app.STATE["sessions"] if item["session_id"] == "S002")
    other["status"] = "cancelled"
    status, response = api(
        "POST",
        "/tools/reschedule_session",
        body=payload(
            "ST001",
            "teen",
            {"session_id": "S001", "new_datetime": "2026-12-26T16:45:00+05:30"},
        ),
    )
    assert status == 200
    assert response["data"]["session"]["start"] == "2026-12-26T16:45:00+05:30"


def test_reschedule_rejects_overlap_with_any_non_cancelled_other_session(api):
    other = next(item for item in app.STATE["sessions"] if item["session_id"] == "S002")
    other["status"] = "completed"
    status, response = api(
        "POST",
        "/tools/reschedule_session",
        body=payload(
            "ST001",
            "teen",
            {"session_id": "S001", "new_datetime": "2026-12-26T16:00:00+05:30"},
        ),
    )
    assert status == 400
    assert "overlap" in response["error"]["message"]


def test_reschedule_accepts_exactly_twelve_hours_notice(api):
    session = next(item for item in app.STATE["sessions"] if item["session_id"] == "S007")
    session["start"] = "2026-12-21T22:00:00+05:30"
    status, response = api(
        "POST",
        "/tools/reschedule_session",
        body=payload(
            "ST007",
            "teen",
            {"session_id": "S007", "new_datetime": "2026-12-24T15:00:00+05:30"},
        ),
    )
    assert status == 200


def test_reschedule_requires_twelve_hours_and_monthly_limit(api):
    status, response = api(
        "POST",
        "/tools/reschedule_session",
        body=payload(
            "ST007",
            "teen",
            {"session_id": "S007", "new_datetime": "2026-12-24T15:00:00+05:30"},
        ),
    )
    assert status == 400
    assert "12 hours" in response["error"]["message"]

    api.action_log_path.write_text(
        "".join(
            json.dumps(
                {
                    "action": "reschedule_session",
                    "student_id": "ST001",
                    "at": app.STATE["meta"]["now"],
                }
            )
            + "\n"
            for _ in range(3)
        ),
        encoding="utf-8",
    )
    status, response = api(
        "POST",
        "/tools/reschedule_session",
        body=payload(
            "ST001",
            "teen",
            {"session_id": "S001", "new_datetime": "2026-12-24T15:00:00+05:30"},
        ),
    )
    assert status == 400
    assert "monthly reschedule limit" in response["error"]["message"]


def test_reschedule_counts_only_same_student_ist_calendar_month(api):
    records = [
        {
            "action": "reschedule_session",
            "student_id": "ST001",
            "at": "2026-11-30T20:30:00Z",
        },
        {
            "action": "reschedule_session",
            "student_id": "ST002",
            "at": app.STATE["meta"]["now"],
        },
    ]
    api.action_log_path.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )
    status, response = api(
        "POST",
        "/tools/reschedule_session",
        body=payload(
            "ST001",
            "teen",
            {"session_id": "S001", "new_datetime": "2026-12-24T15:00:00+05:30"},
        ),
    )
    assert status == 200
    assert len(read_actions(api.action_log_path)) == 3


def test_escalation_creates_coach_task_and_paused_students_can_escalate(api):
    status, response = api(
        "POST",
        "/tools/escalate_to_coach",
        body=payload(
            "ST013",
            "teen",
            {"student_id": "ST013", "reason": "support", "summary": "Please follow up."},
        ),
    )
    assert status == 200
    assert response["data"]["task"] == {
        "task_id": "T-0001",
        "student_id": "ST013",
        "coach_id": "C03",
        "reason": "support",
    }
    assert read_actions(api.action_log_path)[0]["summary"] == "Please follow up."


def test_feedback_creates_sequential_records_and_keeps_text_private_from_response(api):
    for expected_id in ("FB-0001", "FB-0002"):
        status, response = api(
            "POST",
            "/tools/log_feedback",
            body=payload(
                "P001",
                "parent",
                {"student_id": "ST001", "text": "The sessions are helpful."},
            ),
        )
        assert status == 200
        assert response["data"]["feedback"]["feedback_id"] == expected_id
        assert "text" not in response["data"]["feedback"]
    assert [item["feedback_id"] for item in read_actions(api.action_log_path)] == [
        "FB-0001",
        "FB-0002",
    ]


def test_action_tools_reject_unauthorized_requests_without_logging(api):
    cases = [
        (
            "escalate_to_coach",
            payload(
                "P001",
                "parent",
                {"student_id": "ST002", "reason": "other", "summary": "No access"},
            ),
        ),
        (
            "log_feedback",
            payload("ST001", "teen", {"student_id": "ST002", "text": "No access"}),
        ),
    ]
    for tool_name, request in cases:
        status, response = api("POST", f"/tools/{tool_name}", body=request)
        assert status == 403
        assert response["error"]["code"] == "forbidden"
    assert read_actions(api.action_log_path) == []
