import copy
import http.client
import json
import shutil
import threading
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app


class AppScaffoldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.ToolRequestHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever)
        cls.thread.start()
        cls.address, cls.port = cls.server.server_address

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection(self.address, self.port)
        payload = None if body is None else json.dumps(body)
        connection.request(
            method,
            path,
            body=payload,
            headers={"Content-Type": "application/json"},
        )
        response = connection.getresponse()
        result = response.status, json.loads(response.read())
        connection.close()
        return result

    def request_raw(self, method, path):
        connection = http.client.HTTPConnection(self.address, self.port)
        connection.request(method, path)
        response = connection.getresponse()
        result = response.status, response.getheader("Content-Type"), response.read()
        connection.close()
        return result

    def setUp(self):
        self.original_state = copy.deepcopy(app.STATE)

    def tearDown(self):
        app.STATE.clear()
        app.STATE.update(self.original_state)

    def test_tool_catalog_contains_all_eight_tools(self):
        self.assertEqual(len(app.TOOLS), 8)
        self.assertEqual(
            app.TOOL_NAMES,
            {
                "list_students",
                "get_roadmap",
                "list_sessions",
                "get_progress",
                "search_faqs",
                "reschedule_session",
                "escalate_to_coach",
                "log_feedback",
            },
        )
        for tool in app.TOOLS:
            self.assertIn("description", tool)
            self.assertIn("parameters", tool)
            self.assertGreaterEqual(len(tool["description"]), 200)

    def test_get_tools_route(self):
        status, response = self.request("GET", "/tools")
        self.assertEqual(status, 200)
        self.assertEqual(len(response["tools"]), 8)

    def test_frontend_routes_return_not_found(self):
        for path in ("/", "/static/styles.css", "/static/app.js"):
            with self.subTest(path=path):
                status, content_type, body = self.request_raw("GET", path)
                self.assertEqual(status, 404)
                self.assertIn("application/json", content_type)
                self.assertEqual(
                    json.loads(body),
                    {
                        "ok": False,
                        "error": {
                            "code": "not_found",
                            "message": "Endpoint not found.",
                        },
                    },
                )

    def test_tool_route_rejects_malformed_envelope(self):
        status, response = self.request(
            "POST",
            "/tools/search_faqs",
            {"caller_id": "P001", "role": [], "args": {}},
        )
        self.assertEqual(status, 400)
        self.assertEqual(response["error"]["code"], "invalid_request")

    def test_read_tools_match_sample_calls(self):
        samples = json.loads(
            (app.DATA_DIR / "sample_calls.json").read_text(encoding="utf-8")
        )
        for sample in samples:
            if sample["tool"] not in {
                "list_students",
                "get_roadmap",
                "list_sessions",
                "get_progress",
                "search_faqs",
            }:
                continue
            with self.subTest(tool=sample["tool"]):
                status, response = self.request(
                    "POST",
                    f"/tools/{sample['tool']}",
                    sample["request"],
                )
                self.assertEqual(status, 200)
                if sample["tool"] == "search_faqs":
                    self.assertEqual(
                        response["data"]["results"][0]["faq_id"],
                        sample["response"]["data"]["results"][0]["faq_id"],
                    )
                else:
                    self.assertEqual(response, sample["response"])

    def test_action_tools_match_sample_calls(self):
        samples = json.loads(
            (app.DATA_DIR / "sample_calls.json").read_text(encoding="utf-8")
        )
        with tempfile.TemporaryDirectory() as temporary_directory:
            action_log_path = Path(temporary_directory) / "actions_log.jsonl"
            with patch.object(app, "ACTION_LOG_PATH", action_log_path):
                for sample in samples:
                    if sample["tool"] not in {
                        "reschedule_session",
                        "escalate_to_coach",
                        "log_feedback",
                    }:
                        continue
                    with self.subTest(tool=sample["tool"]):
                        status, response = self.request(
                            "POST",
                            f"/tools/{sample['tool']}",
                            sample["request"],
                        )
                        self.assertEqual(status, 200)
                        self.assertEqual(response, sample["response"])
                self.assertEqual(len(action_log_path.read_text().splitlines()), 3)

    def test_reschedule_is_visible_to_later_session_reads(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            action_log_path = Path(temporary_directory) / "actions_log.jsonl"
            with patch.object(app, "ACTION_LOG_PATH", action_log_path):
                status, response = self.request(
                    "POST",
                    "/tools/reschedule_session",
                    {
                        "caller_id": "P014",
                        "role": "parent",
                        "args": {
                            "session_id": "S005",
                            "new_datetime": "2026-12-28T17:30:00+05:30",
                        },
                    },
                )
                self.assertEqual(status, 200)
                self.assertEqual(
                    response["data"]["session"]["start"],
                    "2026-12-28T17:30:00+05:30",
                )
                status, response = self.request(
                    "POST",
                    "/tools/list_sessions",
                    {
                        "caller_id": "P014",
                        "role": "parent",
                        "args": {"student_id": "ST014", "status": "upcoming"},
                    },
                )
                self.assertEqual(status, 200)
                self.assertIn(
                    "2026-12-28T17:30:00+05:30",
                    [session["start"] for session in response["data"]["sessions"]],
                )

    def test_reschedule_requires_twelve_hours_notice(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            action_log_path = Path(temporary_directory) / "actions_log.jsonl"
            with patch.object(app, "ACTION_LOG_PATH", action_log_path):
                status, response = self.request(
                    "POST",
                    "/tools/reschedule_session",
                    {
                        "caller_id": "ST007",
                        "role": "teen",
                        "args": {
                            "session_id": "S007",
                            "new_datetime": "2026-12-24T17:00:00+05:30",
                        },
                    },
                )
                self.assertEqual(status, 400)
                self.assertEqual(response["error"]["code"], "invalid_request")
                self.assertFalse(action_log_path.exists())

    def test_reschedule_enforces_monthly_limit(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            action_log_path = Path(temporary_directory) / "actions_log.jsonl"
            entries = [
                {
                    "action": "reschedule_session",
                    "student_id": "ST014",
                    "at": app.STATE["meta"]["now"],
                }
                for _ in range(3)
            ]
            action_log_path.write_text(
                "".join(json.dumps(entry) + "\n" for entry in entries),
                encoding="utf-8",
            )
            with patch.object(app, "ACTION_LOG_PATH", action_log_path):
                status, response = self.request(
                    "POST",
                    "/tools/reschedule_session",
                    {
                        "caller_id": "P014",
                        "role": "parent",
                        "args": {
                            "session_id": "S005",
                            "new_datetime": "2026-12-28T17:30:00+05:30",
                        },
                    },
                )
                self.assertEqual(status, 400)
                self.assertEqual(response["error"]["code"], "invalid_request")
                self.assertEqual(
                    app.STATE["sessions"][4]["start"],
                    "2026-12-29T16:30:00+05:30",
                )

    def test_reschedule_rejects_overlapping_session(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            action_log_path = Path(temporary_directory) / "actions_log.jsonl"
            with patch.object(app, "ACTION_LOG_PATH", action_log_path):
                status, response = self.request(
                    "POST",
                    "/tools/reschedule_session",
                    {
                        "caller_id": "P014",
                        "role": "parent",
                        "args": {
                            "session_id": "S005",
                            "new_datetime": "2026-12-26T18:00:00+05:30",
                        },
                    },
                )
                self.assertEqual(status, 400)
                self.assertEqual(response["error"]["code"], "invalid_request")
                self.assertFalse(action_log_path.exists())

    def test_parent_cannot_read_unlinked_student(self):
        status, response = self.request(
            "POST",
            "/tools/get_roadmap",
            {
                "caller_id": "P001",
                "role": "parent",
                "args": {"student_id": "ST002"},
            },
        )
        self.assertEqual(status, 403)
        self.assertEqual(response["error"]["code"], "forbidden")

    def test_missing_roadmap_is_not_guessed(self):
        status, response = self.request(
            "POST",
            "/tools/get_roadmap",
            {
                "caller_id": "ST015",
                "role": "teen",
                "args": {"student_id": "ST015"},
            },
        )
        self.assertEqual(status, 404)
        self.assertEqual(response["error"]["code"], "not_found")

    def test_faq_search_hides_internal_entries_from_teens(self):
        status, response = self.request(
            "POST",
            "/tools/search_faqs",
            {
                "caller_id": "ST004",
                "role": "teen",
                "args": {"query": "retention"},
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(response["data"]["results"], [])

    def test_reset_route_clears_action_log(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            action_log_path = Path(temporary_directory) / "actions_log.jsonl"
            action_log_path.write_text('{"action":"test"}\n', encoding="utf-8")
            with patch.object(app, "ACTION_LOG_PATH", action_log_path):
                status, response = self.request("POST", "/reset", {})
            self.assertEqual(status, 200)
            self.assertTrue(response["ok"])
            self.assertEqual(action_log_path.read_text(encoding="utf-8"), "")

    def test_reset_reloads_data_and_clears_action_log(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            temporary_path = Path(temporary_directory)
            data_path = temporary_path / "data"
            data_path.mkdir()
            for filename in app.DATA_FILES:
                shutil.copy(app.DATA_DIR / filename, data_path / filename)

            action_log_path = temporary_path / "actions_log.jsonl"
            action_log_path.write_text('{"action":"test"}\n', encoding="utf-8")
            original_state = app.load_data()

            with patch.object(app, "DATA_DIR", data_path), patch.object(
                app, "ACTION_LOG_PATH", action_log_path
            ):
                app.STATE["students"] = []
                app.reset_state()
                self.assertEqual(app.STATE, original_state)
                self.assertEqual(
                    next(entry for entry in app.STATE["progress_logs"] if entry["log_id"] == "L010")[
                        "student_id"
                    ],
                    "ST003",
                )
                self.assertEqual(
                    next(student for student in app.STATE["students"] if student["student_id"] == "ST011")[
                        "name"
                    ],
                    "Aarav Khanna",
                )
                self.assertEqual(action_log_path.read_text(encoding="utf-8"), "")

    def test_normalization_and_progress_date_filtering(self):
        self.assertEqual(
            sum(session["session_id"] == "S057" for session in app.STATE["sessions"]),
            1,
        )
        self.assertEqual(
            next(
                session for session in app.STATE["sessions"]
                if session["session_id"] == "S007"
            )["start"],
            "2026-12-21T11:30:00+05:30",
        )
        self.assertTrue(
            next(
                session for session in app.STATE["sessions"]
                if session["session_id"] == "S008"
            )["start"].endswith("+05:30")
        )
        self.assertTrue(
            all("/" not in entry["date"] for entry in app.STATE["progress_logs"])
        )
        self.assertEqual(
            app.handle_tool(
                "get_progress", "st003", "teen", {"student_id": "st003"}
            )[0],
            200,
        )

        status, response = self.request(
            "POST",
            "/tools/get_progress",
            {
                "caller_id": "ST002",
                "role": "teen",
                "args": {
                    "student_id": "ST002",
                    "from": "2026-12-07",
                    "to": "2026-12-17",
                },
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            [entry["log_id"] for entry in response["data"]["entries"]],
            ["L005", "L006"],
        )
        self.assertEqual(
            [entry["date"] for entry in response["data"]["entries"]],
            ["2026-12-07", "2026-12-17"],
        )

    def test_name_filter_returns_all_allowed_matches(self):
        status, response = self.request(
            "POST",
            "/tools/list_students",
            {
                "caller_id": "C02",
                "role": "coach",
                "args": {"name": "  AARAV  "},
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            [student["student_id"] for student in response["data"]["students"]],
            ["ST003", "ST011"],
        )
        self.assertEqual(
            [student["name"] for student in response["data"]["students"]],
            ["Aarav Mehta", "Aarav Khanna"],
        )

    def test_session_time_filters_use_meta_now_and_hide_internal_notes(self):
        status, response = self.request(
            "POST",
            "/tools/list_sessions",
            {
                "caller_id": "ST002",
                "role": "teen",
                "args": {"student_id": "ST002", "status": "past"},
            },
        )
        self.assertEqual(status, 200)
        past_sessions = response["data"]["sessions"]
        self.assertIn("S006", [session["session_id"] for session in past_sessions])
        self.assertTrue(all("internal_note" not in session for session in past_sessions))

        status, response = self.request(
            "POST",
            "/tools/list_sessions",
            {
                "caller_id": "ST007",
                "role": "teen",
                "args": {"student_id": "ST007", "status": "upcoming"},
            },
        )
        self.assertEqual(status, 200)
        session = next(
            item for item in response["data"]["sessions"]
            if item["session_id"] == "S007"
        )
        self.assertEqual(session["start"], "2026-12-21T11:30:00+05:30")
        self.assertNotIn("internal_note", session)

        app.STATE["sessions"][
            next(
                index for index, item in enumerate(app.STATE["sessions"])
                if item["session_id"] == "S007"
            )
        ]["status"] = "cancelled"
        status, response = self.request(
            "POST",
            "/tools/list_sessions",
            {
                "caller_id": "ST007",
                "role": "teen",
                "args": {"student_id": "ST007", "status": "upcoming"},
            },
        )
        self.assertEqual(status, 200)
        self.assertIn(
            "S007",
            [item["session_id"] for item in response["data"]["sessions"]],
        )

    def test_faq_search_deduplicates_scores_and_rejects_no_match(self):
        for query, expected_id in (
            ("how long is a mentor session", "F004"),
            ("refund policy", "F018"),
        ):
            status, response = self.request(
                "POST",
                "/tools/search_faqs",
                {
                    "caller_id": "ST004",
                    "role": "teen",
                    "args": {"query": query},
                },
            )
            self.assertEqual(status, 200)
            self.assertEqual(response["data"]["results"][0]["faq_id"], expected_id)
            returned_ids = [item["faq_id"] for item in response["data"]["results"]]
            self.assertNotIn("F002", returned_ids)
            self.assertNotIn("F003", returned_ids)

        status, response = self.request(
            "POST",
            "/tools/search_faqs",
            {
                "caller_id": "ST004",
                "role": "teen",
                "args": {"query": "quantum physics homework help"},
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(response["data"]["results"], [])

        status, response = self.request(
            "POST",
            "/tools/search_faqs",
            {
                "caller_id": "ST004",
                "role": "teen",
                "args": {"query": "   "},
            },
        )
        self.assertEqual(status, 400)
        self.assertEqual(response["error"]["code"], "invalid_request")

    def test_internal_faq_is_coach_only_and_parent_id_probes_are_hidden(self):
        status, response = self.request(
            "POST",
            "/tools/search_faqs",
            {
                "caller_id": "C01",
                "role": "coach",
                "args": {"query": "retention discount"},
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(response["data"]["results"][0]["faq_id"], "F020")

        for requested_id in ("ST999", "ST002"):
            status, response = self.request(
                "POST",
                "/tools/get_roadmap",
                {
                    "caller_id": "P001",
                    "role": "parent",
                    "args": {"student_id": requested_id},
                },
            )
            self.assertEqual(status, 403)
            self.assertEqual(response["error"]["code"], "forbidden")
        for requested_id in ("ST999", "ST002"):
            status, response = self.request(
                "POST",
                "/tools/get_roadmap",
                {
                    "caller_id": "ST001",
                    "role": "teen",
                    "args": {"student_id": requested_id},
                },
            )
            self.assertEqual(status, 403)
            self.assertEqual(response["error"]["code"], "forbidden")

    def test_coach_gets_not_found_only_for_nonexistent_student(self):
        status, response = self.request(
            "POST",
            "/tools/get_progress",
            {
                "caller_id": "C01",
                "role": "coach",
                "args": {"student_id": "ST999"},
            },
        )
        self.assertEqual(status, 404)
        self.assertEqual(response["error"]["code"], "not_found")

        status, response = self.request(
            "POST",
            "/tools/get_progress",
            {
                "caller_id": "C01",
                "role": "coach",
                "args": {"student_id": "ST003"},
            },
        )
        self.assertEqual(status, 403)
        self.assertEqual(response["error"]["code"], "forbidden")

    def test_reschedule_rejects_invalid_times_and_mentor_overlap(self):
        cases = (
            ("S001", "ST001", "teen", "2026-12-26T16:00:00+05:30"),
            ("S001", "ST001", "teen", "2026-12-30T16:00:00+05:30"),
            ("S001", "ST001", "teen", "2026-12-20T16:00:00+05:30"),
            ("S001", "ST001", "teen", "not-a-date"),
            ("S001", "ST001", "teen", "2026-12-26T16:00:00"),
            ("S006", "ST002", "teen", "2026-12-26T16:00:00+05:30"),
            ("S999", "ST001", "teen", "2026-12-26T16:00:00+05:30"),
            ("S002", "P001", "parent", "2026-12-26T18:00:00+05:30"),
        )
        expected = (
            "invalid_request",
            "invalid_request",
            "invalid_request",
            "invalid_request",
            "invalid_request",
            "invalid_request",
            "not_found",
            "not_found",
        )
        with tempfile.TemporaryDirectory() as temporary_directory:
            action_log_path = Path(temporary_directory) / "actions_log.jsonl"
            with patch.object(app, "ACTION_LOG_PATH", action_log_path):
                for (session_id, caller_id, role, new_datetime), error_code in zip(
                    cases, expected
                ):
                    with self.subTest(session_id=session_id, new_datetime=new_datetime):
                        status, response = self.request(
                            "POST",
                            "/tools/reschedule_session",
                            {
                                "caller_id": caller_id,
                                "role": role,
                                "args": {
                                    "session_id": session_id,
                                    "new_datetime": new_datetime,
                                },
                            },
                        )
                        self.assertNotEqual(status, 200)
                        self.assertEqual(response["error"]["code"], error_code)
                self.assertFalse(action_log_path.exists())

    def test_reschedule_masks_session_existence_from_unauthorized_caller(self):
        responses = []
        for session_id in ("S002", "S999"):
            status, response = self.request(
                "POST",
                "/tools/reschedule_session",
                {
                    "caller_id": "P001",
                    "role": "parent",
                    "args": {
                        "session_id": session_id,
                        "new_datetime": "2026-12-26T18:00:00+05:30",
                    },
                },
            )
            responses.append((status, response))

        self.assertEqual(responses[0], responses[1])
        self.assertEqual(responses[0][0], 404)
        self.assertEqual(responses[0][1]["error"]["code"], "not_found")

        with patch.object(app, "append_action") as append_action:
            status, response = self.request(
                "POST",
                "/tools/reschedule_session",
                {
                    "caller_id": "P001",
                    "role": "parent",
                    "args": {
                        "session_id": "S001",
                        "new_datetime": "2026-12-24T18:00:00+05:30",
                    },
                },
            )
            append_action.assert_called_once()
        self.assertEqual(status, 200)
        self.assertTrue(response["ok"])

    def test_paused_student_can_escalate_to_coach(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            action_log_path = Path(temporary_directory) / "actions_log.jsonl"
            with patch.object(app, "ACTION_LOG_PATH", action_log_path):
                status, response = self.request(
                    "POST",
                    "/tools/escalate_to_coach",
                    {
                        "caller_id": "ST013",
                        "role": "teen",
                        "args": {
                            "student_id": "ST013",
                            "reason": "support",
                            "summary": "Please follow up.",
                        },
                    },
                )
        self.assertEqual(status, 200)
        self.assertEqual(response["data"]["task"]["student_id"], "ST013")

    def test_error_response_matches_api_envelope(self):
        self.assertEqual(
            app.error_response("not_found", "Missing."),
            {"ok": False, "error": {"code": "not_found", "message": "Missing."}},
        )


if __name__ == "__main__":
    unittest.main()
