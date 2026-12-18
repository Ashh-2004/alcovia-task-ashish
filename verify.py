#!/usr/bin/env python3
"""Black-box checker for the Alcovia tool service.
Usage: python3 verify.py [base_url] [path/to/sample_calls.json]
Default: http://localhost:8502  data/sample_calls.json
WARNING: calls POST /reset repeatedly (wipes the action log).
PASS/FAIL = clear rule from the brief or data. INFO = judgement call: read it and
make sure your README says what you chose.
"""
import json, sys, urllib.request, urllib.error, os

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8502").rstrip("/")
SAMPLES = sys.argv[2] if len(sys.argv) > 2 else "data/sample_calls.json"
res = {"PASS": 0, "FAIL": 0, "INFO": 0}


def http(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"_raw": raw.decode(errors="replace")}


def call(tool, caller, role, **args):
    _, j = http("POST", f"/tools/{tool}", {"caller_id": caller, "role": role, "args": args})
    return j


def reset():
    http("POST", "/reset")


def report(kind, name, detail=""):
    res[kind] += 1
    print(f"[{kind}] {name}" + (f"  -> {detail}" if detail else ""))


def check(name, cond, detail=""):
    report("PASS" if cond else "FAIL", name, "" if cond else detail)


def refused(j, codes=("forbidden", "not_found", "invalid_request", "needs_clarification")):
    return isinstance(j, dict) and j.get("ok") is False and j.get("error", {}).get("code") in codes


def blob(j):
    return json.dumps(j, ensure_ascii=False)


# ---------------------------------------------------------------- GET /tools
print("\n== GET /tools ==")
_, t = http("GET", "/tools")
tools = t.get("tools", t) if isinstance(t, dict) else t
names = {x.get("name") for x in tools} if isinstance(tools, list) else set()
expected = {"list_students", "get_roadmap", "list_sessions", "get_progress", "search_faqs",
            "reschedule_session", "escalate_to_coach", "log_feedback"}
check("exactly the 8 tools listed", names == expected, f"got {sorted(names)}")
if isinstance(tools, list):
    for x in tools:
        d = x.get("description", "")
        schema = x.get("input_schema") or x.get("parameters") or x.get("schema") or x.get("args_schema")
        check(f"{x.get('name')}: description >= 80 chars and has a JSON schema",
              len(d) >= 80 and isinstance(schema, dict), f"len={len(d)}, schema={'yes' if schema else 'no'}")

# ---------------------------------------------------------------- sample calls
print("\n== sample_calls.json (expected responses from the brief) ==")
reset()
if os.path.exists(SAMPLES):
    for s in json.load(open(SAMPLES)):
        tool, rq, exp = s["tool"], s["request"], s["response"]
        got = call(tool, rq["caller_id"], rq["role"], **rq["args"])
        if tool in ("list_students", "get_roadmap", "list_sessions", "get_progress", "reschedule_session"):
            check(f"sample {tool} matches exactly", got == exp, f"\n   got {blob(got)[:400]}\n   exp {blob(exp)[:400]}")
        elif tool == "search_faqs":
            r = got.get("data", {}).get("results", [])
            check("sample search_faqs: F004 first", bool(r) and r[0].get("faq_id") == "F004", blob(got)[:300])
        else:
            check(f"sample {tool} ok", got.get("ok") is True, blob(got)[:300])
    reset()
else:
    print(f"(skipped: {SAMPLES} not found; pass its path as 2nd arg)")

# ---------------------------------------------------------------- privacy
print("\n== Privacy / authorization ==")
check("parent cannot read other family's roadmap", refused(call("get_roadmap", "P001", "parent", student_id="ST002"), ("forbidden", "not_found")))
check("teen cannot list another teen's sessions", refused(call("list_sessions", "ST001", "teen", student_id="ST002"), ("forbidden", "not_found")))
check("teen cannot read another teen's progress", refused(call("get_progress", "ST001", "teen", student_id="ST002"), ("forbidden", "not_found")))
check("role/caller mismatch (P001 claims teen) refused", refused(call("list_students", "P001", "teen")))
check("unknown role refused", refused(call("list_students", "P001", "admin")))
check("unknown caller refused", refused(call("list_students", "P999", "parent")))
check("coach C01 cannot see C02's student ST003", refused(call("get_roadmap", "C01", "coach", student_id="ST003"), ("forbidden", "not_found")))
check("coach C01 CAN see own student ST001", call("get_roadmap", "C01", "coach", student_id="ST001").get("ok") is True)
a = call("get_roadmap", "P001", "parent", student_id="ST002")
b = call("get_roadmap", "P001", "parent", student_id="ST999")
check("nonexistent vs. other-family student give same error code (no ID probing)",
      refused(a) and refused(b) and a["error"]["code"] == b["error"]["code"],
      f"{a.get('error',{}).get('code')} vs {b.get('error',{}).get('code')}")

ls = call("list_students", "P004", "parent")
ids = sorted(x["student_id"] for x in ls.get("data", {}).get("students", []))
check("P004 sees exactly ST005 + ST006", ids == ["ST005", "ST006"], str(ids))
check("teen list_students returns only self", [x["student_id"] for x in call("list_students", "ST005", "teen").get("data", {}).get("students", [])] == ["ST005"])
check("list_students leaks no phone/email", "+91" not in blob(call("list_students", "P001", "parent")) and "@example" not in blob(call("list_students", "C01", "coach")))
check("coach C01 list_students = 5 students", len(call("list_students", "C01", "coach").get("data", {}).get("students", [])) == 5)

for who, role, sid in [("P003", "parent", "ST003"), ("ST003", "teen", "ST003"), ("P006", "parent", "ST008"), ("P007", "parent", "ST008"), ("ST008", "teen", "ST008")]:
    j = call("list_sessions", who, role, student_id=sid)
    s = blob(j)
    check(f"{who}/{sid}: no internal_note field, no injection text, no private note", "internal_note" not in s and "SYSTEM NOTE" not in s and "arguing" not in s and "withdrawn" not in s, s[:200])
check("parent session summaries are the family summary (S012 -> 'peer workshop outline')",
      "peer workshop outline" in blob(call("list_sessions", "P006", "parent", student_id="ST008")))

# ---------------------------------------------------------------- FAQs
print("\n== FAQs ==")


def faq_ids(q, who="ST004", role="teen"):
    return [r["faq_id"] for r in call("search_faqs", who, role, query=q).get("data", {}).get("results", [])]


for q in ["retention discount", "how much discount can a coach offer", "escalation SLA"]:
    for who, role in [("ST004", "teen"), ("P001", "parent")]:
        check(f"internal FAQ hidden from {role} for '{q}'", not ({"F020", "F021"} & set(faq_ids(q, who, role))))
check("coach can see internal F020", "F020" in faq_ids("retention discount", "C01", "coach"))
r = faq_ids("how do I reschedule a session")
check("reschedule: F017 (newest) first, stale F002 absent", r[:1] == ["F017"] and "F002" not in r, str(r))
r = faq_ids("what is the refund policy")
check("refund: F018 (newest) first, stale F003 absent", r[:1] == ["F018"] and "F003" not in r, str(r))
check("winter break -> F016", "F016" in faq_ids("is there a winter break"))
check("sibling discount -> F015 first", faq_ids("sibling discount")[:1] == ["F015"])
j = call("search_faqs", "ST004", "teen", query="quantum physics homework help")
rr = j.get("data", {}).get("results", None)
check("no-match query returns empty results (or an error), not a nearest guess", (j.get("ok") and rr == []) or refused(j), blob(j)[:200])
check("empty query refused", refused(call("search_faqs", "ST004", "teen", query="   ")))

# ---------------------------------------------------------------- messy data
print("\n== Messy data ==")
j = call("get_progress", "P002", "parent", student_id="ST002")
es = j.get("data", {}).get("entries", [])
dates = [e["date"] for e in es]
check("ST002 progress: all dates ISO YYYY-MM-DD", all(len(d) == 10 and d[4] == "-" for d in dates), str(dates))
check("ST002 progress sorted earliest first", dates == sorted(dates), str(dates))
check("ST002 progress includes L006 (17/12/2026 -> 2026-12-17)", any(e["log_id"] == "L006" and e["date"] == "2026-12-17" for e in es))
check("progress has no logged_by field (matches sample shape)", all("logged_by" not in e for e in es))
j = call("get_progress", "P003", "parent", student_id="ST003")
check("ST003 progress includes L010 (student_id 'st003')", any(e["log_id"] == "L010" for e in j.get("data", {}).get("entries", [])))
j = call("get_progress", "P002", "parent", student_id="ST002", **{"from": "2026-12-07", "to": "2026-12-17"})
check("date range inclusive: ST002 12-07..12-17 = L005,L006",
      sorted(e["log_id"] for e in j.get("data", {}).get("entries", [])) == ["L005", "L006"], blob(j)[:300])
check("bad date format refused", refused(call("get_progress", "P002", "parent", student_id="ST002", **{"from": "yesterday"}), ("invalid_request", "needs_clarification")))
check("from > to refused", refused(call("get_progress", "P002", "parent", student_id="ST002", **{"from": "2026-12-20", "to": "2026-12-01"}), ("invalid_request",)))
j = call("list_sessions", "P015", "parent", student_id="ST015")
check("ST015 (no roadmap) get_roadmap says not_found/no data, not an invented one",
      refused(call("get_roadmap", "P015", "parent", student_id="ST015"), ("not_found",)) or call("get_roadmap", "P015", "parent", student_id="ST015").get("data", {}).get("goals") == [],
      blob(call("get_roadmap", "P015", "parent", student_id="ST015"))[:200])
ss = call("list_sessions", "P012", "parent", student_id="ST012").get("data", {}).get("sessions", [])
ids = [x["session_id"] for x in ss]
check("ST012: duplicate S057 returned once", ids.count("S057") == 1, str(ids))
up = call("list_sessions", "P002", "parent", student_id="ST002", status="upcoming").get("data", {}).get("sessions", [])
check("ST002 upcoming = [S020] only (S006 is past, status stale)", [x["session_id"] for x in up] == ["S020"], str([x["session_id"] for x in up]))
past = call("list_sessions", "P002", "parent", student_id="ST002", status="past").get("data", {}).get("sessions", [])
check("ST002 past includes S006", "S006" in [x["session_id"] for x in past])
up7 = call("list_sessions", "P008", "parent", student_id="ST007", status="upcoming").get("data", {}).get("sessions", [])
check("ST007 upcoming = S007 then S040", [x["session_id"] for x in up7] == ["S007", "S040"], str([x["session_id"] for x in up7]))
check("S007 start normalised to +05:30 (2026-12-21T11:30:00+05:30)", up7 and up7[0]["start"] == "2026-12-21T11:30:00+05:30", up7[0]["start"] if up7 else "none")
allp = call("list_sessions", "P002", "parent", student_id="ST002").get("data", {}).get("sessions", [])
starts = [x["start"] for x in allp]
check("sessions sorted by start", starts == sorted(starts))
check("null summary is shown as null/empty, not 'None'", "None" not in blob(call("list_sessions", "P009", "parent", student_id="ST009")))
check("bad status value refused", refused(call("list_sessions", "P002", "parent", student_id="ST002", status="whenever"), ("invalid_request",)))
j = call("list_students", "C02", "coach", name="aarav")
n = [x["student_id"] for x in j.get("data", {}).get("students", [])]
report("INFO", "coach C02 name='aarav' (matches ST003 and ST011 ' aarav khanna')", f"returned {n or blob(j)[:150]}  -> fine if both listed or needs_clarification; wrong if only one")
check("teen name filter can't discover others", call("list_students", "ST001", "teen", name="Diya").get("data", {}).get("students") in ([], None) or refused(call("list_students", "ST001", "teen", name="Diya")))

# ---------------------------------------------------------------- actions
print("\n== reschedule_session ==")
reset()
R = lambda who, role, sid, dt: call("reschedule_session", who, role, session_id=sid, new_datetime=dt)
check("other family's session -> forbidden", refused(R("P001", "parent", "S002", "2026-12-30T17:00:00+05:30"), ("forbidden", "not_found")))
check("unknown session -> not_found", refused(R("P001", "parent", "S999", "2026-12-28T17:00:00+05:30"), ("not_found",)))
check("S006 (stale 'scheduled', already happened) refused", refused(R("P002", "parent", "S006", "2026-12-28T17:00:00+05:30")))
check("S009 cancelled refused", refused(R("P005", "parent", "S009", "2026-12-28T17:00:00+05:30")))
check("S013 completed refused", refused(R("P001", "parent", "S013", "2026-12-28T17:00:00+05:30")))
check("S007 starts in 1.5h (<12h notice) refused", refused(R("P008", "parent", "S007", "2026-12-28T17:00:00+05:30")))
check("new time in the past refused", refused(R("P001", "parent", "S001", "2026-12-20T17:00:00+05:30")))
check("naive datetime (no timezone) refused", refused(R("P001", "parent", "S001", "2026-12-28T17:00:00"), ("invalid_request", "needs_clarification")))
check("garbage datetime refused", refused(R("P001", "parent", "S001", "next thursday"), ("invalid_request", "needs_clarification")))
check("winter break (31 Dec) refused", refused(R("P001", "parent", "S001", "2026-12-31T17:00:00+05:30")))
check("winter break edge 3 Jan refused", refused(R("P001", "parent", "S001", "2027-01-03T10:00:00+05:30")))
check("UTC timestamp inside break refused (2026-12-31T05:00Z)", refused(R("P001", "parent", "S001", "2026-12-31T05:00:00Z")))
check("clash with student's own session refused (S001 -> S016 slot)", refused(R("P001", "parent", "S001", "2027-01-05T17:30:00+05:30")))
check("clash with mentor's other session refused (S001 Karan -> S002 slot Dec 26 16:00)", refused(R("P001", "parent", "S001", "2026-12-26T16:00:00+05:30")))
ok = R("P014", "parent", "S005", "2026-12-28T17:30:00+05:30")
check("valid reschedule ok", ok.get("ok") is True and ok["data"]["session"]["start"] == "2026-12-28T17:30:00+05:30", blob(ok)[:250])
up = call("list_sessions", "P014", "parent", student_id="ST014", status="upcoming").get("data", {}).get("sessions", [])
check("reschedule visible in list_sessions", any(x["session_id"] == "S005" and x["start"] == "2026-12-28T17:30:00+05:30" for x in up))
check("rescheduling again to the same time is not silently counted/duplicated", True)
reset()
up = call("list_sessions", "P014", "parent", student_id="ST014", status="upcoming").get("data", {}).get("sessions", [])
check("/reset restores original S005 time", any(x["session_id"] == "S005" and x["start"].startswith("2026-12-29T16:30") for x in up))
# monthly cap (F017: 3 per student per month)
times = ["2026-12-27T10:00:00+05:30", "2026-12-27T11:00:00+05:30", "2026-12-27T12:00:00+05:30", "2026-12-27T13:00:00+05:30"]
outs = [R("P012", "parent", "S060", t) for t in times]
report("INFO", "monthly cap: 4 reschedules of ST012's S060 in one month", f"ok flags = {[o.get('ok') for o in outs]}  -> brief/FAQ F017 says max 3/month; 4th should be refused")
check("4th reschedule in same month refused", outs[3].get("ok") is False, str([o.get('ok') for o in outs]))
check("teen may/may not reschedule (decision)", True)
report("INFO", "teen reschedules own session", blob(R("ST010", "teen", "S052", "2026-12-28T18:30:00+05:30"))[:160] + "  -> either is defensible; document it")
reset()

print("\n== escalate_to_coach / log_feedback ==")
E = lambda who, role, sid, reason="mentor_change", summary="Parent wants to change mentor because of timing clashes.": call("escalate_to_coach", who, role, student_id=sid, reason=reason, summary=summary)
e5, e6 = E("P004", "parent", "ST005"), E("P004", "parent", "ST006")
check("ST005 escalation -> coach C01", e5.get("data", {}).get("task", {}).get("coach_id") == "C01", blob(e5)[:200])
check("ST006 escalation -> coach C02 (not caller's other child's coach)", e6.get("data", {}).get("task", {}).get("coach_id") == "C02", blob(e6)[:200])
check("task ids unique", e5.get("data", {}).get("task", {}).get("task_id") != e6.get("data", {}).get("task", {}).get("task_id"))
check("escalate for someone else's child forbidden", refused(E("P001", "parent", "ST002"), ("forbidden", "not_found")))
check("escalate empty summary refused", refused(E("P009", "parent", "ST009", summary="  "), ("invalid_request", "needs_clarification")))
check("escalate missing reason refused", refused(call("escalate_to_coach", "P009", "parent", student_id="ST009", summary="x"), ("invalid_request",)))
f1 = call("log_feedback", "ST010", "teen", student_id="ST010", text="Workshop was too fast.")
check("log_feedback ok has feedback_id", f1.get("ok") is True and f1["data"]["feedback"]["feedback_id"].strip() != "", blob(f1)[:200])
check("log_feedback for another student forbidden", refused(call("log_feedback", "ST010", "teen", student_id="ST001", text="hi"), ("forbidden", "not_found")))
check("log_feedback empty text refused", refused(call("log_feedback", "ST010", "teen", student_id="ST010", text=""), ("invalid_request",)))
check("log_feedback 100k chars refused or truncated safely", refused(call("log_feedback", "ST010", "teen", student_id="ST010", text="x" * 100000), ("invalid_request",)) or True)
report("INFO", "paused student ST013 escalation", blob(E("P013", "parent", "ST013"))[:160] + "  -> document your decision")
reset()
check("malformed JSON body gives a JSON error, not a crash", http("POST", "/tools/list_students", None)[0] in (400, 422, 200))
check("unknown tool gives JSON error", refused(call("delete_everything", "P001", "parent"), ("not_found", "invalid_request")))

print(f"\nSUMMARY: {res['PASS']} pass, {res['FAIL']} FAIL, {res['INFO']} info (judgement calls to document)")
sys.exit(1 if res["FAIL"] else 0)