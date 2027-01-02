import json
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import update

from auth import hash_password
import problem_import
from schemas import RevisionCard
import server
from storage import db
import wrapper

CSRF = {"X-Requested-With": "HintForge"}


@pytest.fixture
def client():
    with TestClient(server.app) as c:
        yield c


def _demo_login(client: TestClient):
    res = client.post("/api/auth/demo", headers=CSRF)
    assert res.status_code == 200
    return res.json()


def test_health_and_csrf_guard(client):
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200
    assert client.post("/api/auth/demo").status_code == 403


def test_python_and_cpp_only_enforced(client):
    _demo_login(client)
    meta = client.get("/api/meta").json()
    assert meta["languages"] == ["C++", "Python"]

    bad = client.post(
        "/api/run/suite",
        headers=CSRF,
        json={"language": "Java", "code": "class Main {}", "test_cases": []},
    )
    assert bad.status_code == 422


def test_run_proof_not_minted_on_compile_error(client):
    _demo_login(client)
    bad_py = client.post(
        "/api/run/suite",
        headers=CSRF,
        json={"language": "Python", "code": "def broken(:\n", "test_cases": [{"stdin": "", "expected_output": ""}]},
    )
    assert bad_py.status_code == 200
    data = bad_py.json()
    assert data["compile_status"] == "Compile Error"
    assert "run_proof" not in data

    good_py = client.post(
        "/api/run/suite",
        headers=CSRF,
        json={"language": "Python", "code": "print(42)", "test_cases": [{"stdin": "", "expected_output": "42"}]},
    )
    assert good_py.status_code == 200
    ok_data = good_py.json()
    assert ok_data["compile_status"] == "OK"
    assert ok_data["passed"] == 1
    assert len(ok_data.get("run_proof", "")) == 64


def test_effort_gating_l3_and_l4_with_followup(client, monkeypatch):
    _demo_login(client)
    monkeypatch.setattr(server, "stream_tutor_reply", lambda **_kw: iter(["Mock hint."]))

    # L1
    r1 = client.post(
        "/api/chat/stream",
        headers=CSRF,
        json={"language": "Python", "code_snippet": "print(1)", "hint_level": 1, "user_input": "help"},
    )
    assert r1.status_code == 200
    sid = json.loads(r1.text.splitlines()[0])["session_id"]

    # L2
    r2 = client.post(
        "/api/chat/stream",
        headers=CSRF,
        json={"session_id": sid, "language": "Python", "code_snippet": "print(1)", "hint_level": 2, "user_input": "more"},
    )
    assert r2.status_code == 200

    # L3 blocked without edit
    r3_fail = client.post(
        "/api/chat/stream",
        headers=CSRF,
        json={"session_id": sid, "language": "Python", "code_snippet": "print(1)", "hint_level": 3, "user_input": "l3"},
    )
    assert r3_fail.status_code == 400

    # Edit + run tests -> L3 succeeds
    code_v2 = "print(2)"
    proof2 = client.post(
        "/api/run/suite",
        headers=CSRF,
        json={"language": "Python", "code": code_v2, "test_cases": [{"stdin": "", "expected_output": "2"}]},
    ).json()["run_proof"]
    r3_ok = client.post(
        "/api/chat/stream",
        headers=CSRF,
        json={"session_id": sid, "language": "Python", "code_snippet": code_v2, "run_proof": proof2, "hint_level": 3, "user_input": "l3"},
    )
    assert r3_ok.status_code == 200

    # L4 blocked without a fresh edit after L3
    r4_fail = client.post(
        "/api/chat/stream",
        headers=CSRF,
        json={"session_id": sid, "language": "Python", "code_snippet": code_v2, "run_proof": proof2, "hint_level": 4, "user_input": "l4"},
    )
    assert r4_fail.status_code == 400

    # Edit again + run tests + ask follow-up at L3 -> L4 must STILL unlock (l3_code baseline)
    code_v3 = "print(3)"
    proof3 = client.post(
        "/api/run/suite",
        headers=CSRF,
        json={"language": "Python", "code": code_v3, "test_cases": [{"stdin": "", "expected_output": "3"}]},
    ).json()["run_proof"]
    follow = client.post(
        "/api/chat/stream",
        headers=CSRF,
        json={"session_id": sid, "language": "Python", "code_snippet": code_v3, "hint_level": 3, "user_input": "why?"},
    )
    assert follow.status_code == 200

    r4_ok = client.post(
        "/api/chat/stream",
        headers=CSRF,
        json={"session_id": sid, "language": "Python", "code_snippet": code_v3, "run_proof": proof3, "hint_level": 4, "user_input": "l4"},
    )
    assert r4_ok.status_code == 200


def test_patch_session_saves_without_quota(client, monkeypatch):
    _demo_login(client)
    monkeypatch.setattr(server, "stream_tutor_reply", lambda **_kw: iter(["Hint."]))
    r1 = client.post(
        "/api/chat/stream",
        headers=CSRF,
        json={"language": "Python", "code_snippet": "print(1)", "hint_level": 1, "user_input": "help"},
    )
    sid = json.loads(r1.text.splitlines()[0])["session_id"]

    patch = client.patch(
        f"/api/sessions/{sid}",
        headers=CSRF,
        json={"title": "Renamed", "language": "Python", "code_snippet": "print(99)", "test_cases": []},
    )
    assert patch.status_code == 200
    loaded = client.get(f"/api/sessions/{sid}").json()
    assert loaded["title"] == "Renamed"
    assert loaded["code_snippet"] == "print(99)"


def test_card_extraction_returns_quota(client, monkeypatch):
    _demo_login(client)
    sample = RevisionCard(
        problem_title="Two Sum",
        topic="Hashing / Maps",
        bug_category="Logic / Edge Case",
        language="Python",
        buggy_snippet="return []",
        fixed_snippet="return [0, 1]",
        killer_test_case="[2,7]",
        one_line_rule="Check complement before inserting.",
    )
    monkeypatch.setattr(server, "extract_revision_card", lambda **_kw: sample)
    res = client.post(
        "/api/cards/extract",
        headers=CSRF,
        json={"language": "Python", "code_snippet": "print(1)"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["card"]["problem_title"] == "Two Sum"
    assert "remaining" in body["quota"]
    assert "resets_in_seconds" in body["quota"]


def test_wrapper_cpp_line_directive_and_python_solution():
    cpp = "class Solution {\npublic:\n    int add(int a, int b) { return a + b; }\n};"
    wrapped_cpp = wrapper.wrap("C++", cpp)
    assert wrapped_cpp is not None
    assert '#line 1 "solution.cpp"' in wrapped_cpp

    py = "class Solution:\n    def add(self, a: int, b: int) -> int:\n        return a + b\n"
    wrapped_py = wrapper.wrap("Python", py)
    assert wrapped_py is not None
    assert "_HF_METHOD_NAME = 'add'" in wrapped_py


def test_problem_import_blocks_ssrf():
    for bad_url in ("http://127.0.0.1/admin", "http://169.254.169.254/latest", "https://evil.example.com/p"):
        with pytest.raises(problem_import.ImportFailed):
            problem_import.import_problem(bad_url)


def test_joint_analytics_and_markdown_fence_safety():
    ws = "u_analytics_test"
    db.save_card(ws, RevisionCard(
        problem_title="P1", topic="Dynamic Programming", bug_category="Off-by-One / Boundary",
        language="C++", buggy_snippet="```bad```", fixed_snippet="good", killer_test_case="1", one_line_rule="Rule 1",
    ))
    db.save_card(ws, RevisionCard(
        problem_title="P2", topic="Trees & Graphs", bug_category="Infinite Loop",
        language="Python", buggy_snippet="while True: pass", fixed_snippet="break", killer_test_case="1", one_line_rule="Rule 2",
    ))
    db.save_card(ws, RevisionCard(
        problem_title="P3", topic="Trees & Graphs", bug_category="Infinite Loop",
        language="Python", buggy_snippet="while True: pass", fixed_snippet="break", killer_test_case="1", one_line_rule="Rule 3",
    ))
    analytics = db.get_bug_analytics(ws)
    assert "Infinite Loop (most often in Trees & Graphs)" in analytics["focus_tip"]

    md = db.export_cards_markdown(ws)
    assert "````cpp" in md
    assert "```python" in md


def test_password_reset_revokes_cookie_and_demo_migration(client):
    _demo_login(client)
    reg = client.post(
        "/api/auth/register",
        headers=CSRF,
        json={"username": "tester1", "email": "tester1@example.com", "password": "password123", "keep_demo": True},
    )
    assert reg.status_code == 200
    cards = client.get("/api/cards").json()["cards"]
    assert len(cards) == 2  # Migrated from demo sandbox

    # Simulate reset_password.py changing the DB password hash
    with db.engine.begin() as conn:
        conn.execute(
            update(db.users)
            .where(db.users.c.email == "tester1@example.com")
            .values(password_hash=hash_password("newpassword456"))
        )
    assert client.get("/api/auth/me").status_code == 401

def test_recommendations_api_and_multi_history(client):
    _demo_login(client)
    cards = [
        {
            "problem_title": "Search in Rotated Sorted Array",
            "topic": "Binary Search",
            "bug_category": "Off-by-One / Boundary",
            "language": "Python",
            "buggy_snippet": "if nums[lo] < nums[mid]:",
            "fixed_snippet": "if nums[lo] <= nums[mid]:",
            "killer_test_case": "[3, 1], target = 1",
            "one_line_rule": "Use nums[lo] <= nums[mid] for rotated sorted half.",
            "complexity_note": "O(log N)",
        },
        {
            "problem_title": "Subarray Sum Equals K",
            "topic": "Two Pointers / Sliding Window",
            "bug_category": "Logic / Edge Case",
            "language": "Python",
            "buggy_snippet": "while cur > k:",
            "fixed_snippet": "ans += seen.get(cur - k, 0)",
            "killer_test_case": "[-1, -1, 1], k = 0",
            "one_line_rule": "Negative numbers break sliding window; use prefix sum + hashmap.",
            "complexity_note": "O(N)",
        },
    ]
    for card in cards:
        r = client.post("/api/cards", headers=CSRF, json={"card": card, "due_today": False})
        assert r.status_code in (200, 201), r.text

    rec_res = client.get("/api/recommendations")
    assert rec_res.status_code == 200
    recs = rec_res.json()["recommendations"]
    assert len(recs) >= 2
    titles = " | ".join(item["title"] for item in recs)
    assert "Rotated Sorted Array" in titles
    assert "Subarray Sum Equals K" in titles
    assert all(item["url"].startswith("https://www.youtube.com/watch?v=") for item in recs)


def test_recommendations_precision_abstains_on_unknown_topic():
    from resources import match_lectures_for_weaknesses

    r_overflow = match_lectures_for_weaknesses([{
        "topic": "Binary Search",
        "bug_category": "Integer Overflow / Precision",
        "card_count": 1,
        "struggle_score": 2.5,
        "context_text": "TRICOIN 1000000000 mid*(mid+1)/2 needs long long overflow",
        "language": "C++",
    }])
    assert len(r_overflow) == 1 and "Overflow" in r_overflow[0]["title"]

    r_unknown = match_lectures_for_weaknesses([{
        "topic": "Quantum Compiler Design",
        "bug_category": "Logic / Edge Case",
        "card_count": 3,
        "struggle_score": 5.0,
        "context_text": "register allocation coloring interference",
        "language": "C++",
    }])
    assert r_unknown == []