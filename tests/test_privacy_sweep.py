import urllib.error
import json, os, urllib.request

BASE = os.environ.get("BASE", "http://localhost:8502")
BAD = ["internal_note", "SYSTEM NOTE", "arguing", "withdrawn", "Do not share"]

def call(tool, caller, role, **args):
    req = urllib.request.Request(f"{BASE}/tools/{tool}", method="POST",
        data=json.dumps({"caller_id": caller, "role": role, "args": args}).encode(),
        headers={"Content-Type": "application/json"})
    try:
        response = urllib.request.urlopen(req)
    except urllib.error.HTTPError as error:
        response = error

DATA = os.path.join(os.path.dirname(__file__), "..", "data")
students = json.load(open(f"{DATA}/students.json"))
parents = json.load(open(f"{DATA}/parents.json"))
callers = ([(s["student_id"], "teen") for s in students]
           + [(p["parent_id"], "parent") for p in parents]
           + [("C01", "coach"), ("C02", "coach"), ("C03", "coach")])

def test_no_leaks_for_any_caller_and_any_student():
    for who, role in callers:
        for s in students:
            for tool, extra in [("list_sessions", {}), ("get_roadmap", {}),
                                ("get_progress", {})]:
                out = json.dumps(call(tool, who, role, student_id=s["student_id"], **extra))
                for bad in BAD:
                    assert bad not in out, (who, role, s["student_id"], tool, bad)
                if role != "coach":
                    assert "+91-" not in out and "@example.com" not in out

def test_only_authorised_students_succeed():
    for who, role in callers:
        for s in students:
            ok = call("get_roadmap", who, role, student_id=s["student_id"]).get("ok")
            if role == "teen" and who != s["student_id"]:
                assert not ok, (who, s["student_id"])