import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

import app


ROOT = Path(__file__).resolve().parent.parent
SAMPLE_CALLS = json.loads((ROOT / "data" / "sample_calls.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def base_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), app.ToolRequestHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def clean_state():
    with app.STATE_LOCK:
        app.reset_state()
    yield
    with app.STATE_LOCK:
        app.reset_state()


def http_json(url, method="GET", payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


# 1. Endpoint & Contract Tests (HTTP)

def test_get_tools_schema(base_url):
    status, body = http_json(f"{base_url}/tools")
    assert status == 200
    tools = body["tools"]
    assert {t["name"] for t in tools} == app.TOOL_NAMES
    for tool in tools:
        assert tool["description"].strip()
        assert tool["parameters"]["type"] == "object"
        assert tool["parameters"]["additionalProperties"] is False


@pytest.mark.parametrize("sample", SAMPLE_CALLS, ids=lambda s: s["tool"])
def test_sample_calls_exact_contract(base_url, sample):
    status, body = http_json(
        f"{base_url}/tools/{sample['tool']}",
        method="POST",
        payload=sample["request"],
    )
    assert status == 200
    if sample["tool"] == "search_faqs":
        assert body["ok"] is True
        expected_first = sample["response"]["data"]["results"][0]
        assert body["data"]["results"][0] == expected_first
    else:
        assert body == sample["response"]


def test_http_routing_and_malformed_requests(base_url):
    assert http_json(f"{base_url}/unknown")[0] == 404
    assert http_json(f"{base_url}/tools/nonexistent", "POST", {"caller_id": "P001", "role": "parent", "args": {}})[0] == 404
    status, body = http_json(f"{base_url}/tools/list_students", "POST", {"caller_id": "P001", "role": "admin", "args": {}})
    assert status == 400
    assert body["error"]["code"] == "invalid_request"


# 2. Exhaustive Privacy Sweep (In-Process)

def test_privacy_sweep_all_unauthorized_student_access():
    all_student_ids = {s["student_id"] for s in app.STATE["students"]}
    callers = (
        [(s["student_id"], "teen") for s in app.STATE["students"]]
        + [(p["parent_id"], "parent") for p in app.STATE["parents"]]
        + [(c["coach_id"], "coach") for c in app.STATE["coaches"]]
    )

    for caller_id, role in callers:
        status, res = app.handle_tool("list_students", caller_id, role, {})
        assert status == 200
        allowed_ids = {s["student_id"] for s in res["data"]["students"]}
        forbidden_ids = all_student_ids - allowed_ids

        for target_id in forbidden_ids:
            for tool, args in (
                ("get_roadmap", {"student_id": target_id}),
                ("list_sessions", {"student_id": target_id}),
                ("get_progress", {"student_id": target_id}),
                ("escalate_to_coach", {"student_id": target_id, "reason": "other", "summary": "test"}),
                ("log_feedback", {"student_id": target_id, "text": "test"}),
            ):
                code, err = app.handle_tool(tool, caller_id, role, args)
                assert code == 403, f"{role} {caller_id} accessed {target_id} via {tool}"
                assert err["ok"] is False
                assert err["error"]["code"] == "forbidden"


def test_privacy_sweep_reschedule_and_internal_faqs():
    # Teens and parents cannot reschedule other students' sessions or enumerate unknown IDs
    for caller_id, role in [("ST001", "teen"), ("P001", "parent")]:
        code, body = app.handle_tool(
            "reschedule_session",
            caller_id,
            role,
            {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
        )
        assert code == 403
        assert body["error"]["code"] == "forbidden"

        code_missing, body_missing = app.handle_tool(
            "reschedule_session",
            caller_id,
            role,
            {"session_id": "S999", "new_datetime": "2026-12-28T17:30:00+05:30"},
        )
        assert code_missing == 403
        assert body_missing["error"]["code"] == "forbidden"

    # Coaches get 404 for nonexistent session IDs, 403 for unassigned students
    code_coach_missing, body_coach_missing = app.handle_tool(
        "reschedule_session",
        "C01",
        "coach",
        {"session_id": "S999", "new_datetime": "2026-12-28T17:30:00+05:30"},
    )
    assert code_coach_missing == 404
    assert body_coach_missing["error"]["code"] == "not_found"

    # Internal FAQs are hidden from teens and parents
    internal_faqs = [f for f in app.STATE["faqs"] if f["audience"] == "internal"]
    for faq in internal_faqs:
        for caller_id, role in [("ST001", "teen"), ("P001", "parent")]:
            _, res = app.handle_tool("search_faqs", caller_id, role, {"query": faq["question"]})
            returned_ids = {r["faq_id"] for r in res["data"]["results"]}
            assert faq["faq_id"] not in returned_ids


# 3. Messy Data & Edge Cases

def test_messy_data_normalization_and_sanitization():
    # Duplicate S057 deduplicated
    s057_matches = [s for s in app.STATE["sessions"] if s["session_id"] == "S057"]
    assert len(s057_matches) == 1

    # Superseded FAQs (F002, F003) omitted in favor of F017, F018
    faq_ids = {f["faq_id"] for f in app.STATE["faqs"]}
    assert "F017" in faq_ids and "F002" not in faq_ids
    assert "F018" in faq_ids and "F003" not in faq_ids

    # Missing roadmap returns not_found, never guessed
    code, body = app.handle_tool("get_roadmap", "ST015", "teen", {"student_id": "ST015"})
    assert code == 404
    assert body["error"]["code"] == "not_found"

    # Prompt injection (S010) and internal notes (S012) are never leaked in session_result
    for session in app.STATE["sessions"]:
        if session["session_id"] in {"S010", "S012"}:
            out = app.session_result(session)
            assert set(out.keys()) == {
                "session_id", "student_id", "type", "mentor_name",
                "start", "duration_min", "status", "summary",
            }
            assert "internal_notes" not in out


def test_faq_empty_and_no_match():
    code, body = app.handle_tool("search_faqs", "ST001", "teen", {"query": "   "})
    assert code == 400
    assert body["error"]["code"] == "invalid_request"

    code, body = app.handle_tool("search_faqs", "ST001", "teen", {"query": "quantum spaceship zebra"})
    assert code == 200
    assert body["data"]["results"] == []


# 4. Action Rules, Mutations, Action Log, and Reset

def test_reschedule_guardrails():
    # Winter break blocked (2026-12-30 to 2027-01-03)
    code, body = app.handle_tool(
        "reschedule_session",
        "P014",
        "parent",
        {"session_id": "S005", "new_datetime": "2026-12-31T15:00:00+05:30"},
    )
    assert code == 400
    assert body["error"]["code"] == "invalid_request"

    # Naive datetime (no timezone) blocked
    code, body = app.handle_tool(
        "reschedule_session",
        "P014",
        "parent",
        {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00"},
    )
    assert code == 400
    assert body["error"]["code"] == "invalid_request"

    # Monthly limit (max 3 reschedules per student per calendar month)
    times = [
        "2026-12-26T17:00:00+05:30",
        "2026-12-27T17:00:00+05:30",
        "2026-12-28T17:00:00+05:30",
        "2026-12-29T17:00:00+05:30",
    ]
    for idx, dt in enumerate(times):
        code, body = app.handle_tool(
            "reschedule_session",
            "P014",
            "parent",
            {"session_id": "S005", "new_datetime": dt},
        )
        if idx < 3:
            assert code == 200
        else:
            assert code == 400
            assert body["error"]["code"] == "invalid_request"


def test_action_persistence_visibility_and_reset(base_url):
    # Reschedule S005 and verify visibility in list_sessions + actions_log.jsonl
    new_dt = "2026-12-28T17:30:00+05:30"
    status, _ = http_json(
        f"{base_url}/tools/reschedule_session",
        "POST",
        {"caller_id": "P014", "role": "parent", "args": {"session_id": "S005", "new_datetime": new_dt}},
    )
    assert status == 200

    _, sessions_res = http_json(
        f"{base_url}/tools/list_sessions",
        "POST",
        {"caller_id": "P014", "role": "parent", "args": {"student_id": "ST014", "status": "upcoming"}},
    )
    s005 = next(s for s in sessions_res["data"]["sessions"] if s["session_id"] == "S005")
    assert s005["start"] == new_dt
    assert len(app.read_action_log()) == 1

    # Reset restores original data and clears actions_log.jsonl
    reset_status, reset_body = http_json(f"{base_url}/reset", "POST", {})
    assert reset_status == 200
    assert reset_body["ok"] is True
    assert app.read_action_log() == []

    _, sessions_after = http_json(
        f"{base_url}/tools/list_sessions",
        "POST",
        {"caller_id": "P014", "role": "parent", "args": {"student_id": "ST014", "status": "upcoming"}},
    )
    s005_after = next(s for s in sessions_after["data"]["sessions"] if s["session_id"] == "S005")
    assert s005_after["start"] != new_dt