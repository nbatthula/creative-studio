"""Web API tests. The campaign runner is a fake, so no API calls are made."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studio.web import create_app

PASSWORD = "test-pass"
AUTH = {"X-Studio-Password": PASSWORD}


def fake_run(brief: dict) -> dict:
    return {
        "status": "approved",
        "verdict": "APPROVED",
        "revisions": 0,
        "brief": brief,
        "copy": {"variants": [{"style": "inspirational", "caption": "Hi", "hashtags": ["#a"], "image_prompt": "x"}]},
        "images": {"inspirational": {"uri": str(brief["_out"] / "campaigns" / "a.webp"), "b64": "AAAA"}},
        "critique": {"copy_scores": {"inspirational": 8}, "image_scores": {"inspirational": 8},
                     "copy_feedback": "", "design_feedback": ""},
        "tasks": [],
        "timeline": [{"title": "Launch", "owner": "pm", "days_from_start": 0}],
    }


def _wait(client: TestClient, run_id: str) -> dict:
    for _ in range(100):
        run = client.get(f"/api/runs/{run_id}", headers=AUTH).json()
        if run["status"] != "running":
            return run
        time.sleep(0.02)
    raise AssertionError("run did not finish")


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    out = tmp_path / "output"
    out.mkdir()

    def runner(brief: dict, on_step=None) -> dict:
        for node in ("strategist", "copywriter"):
            if on_step:
                on_step(node)
        return fake_run({**brief, "_out": out})

    app = create_app(password=PASSWORD, output_dir=out, run_campaign=runner, daily_cap=2)
    return TestClient(app)


BRIEF = {"product": "Bottle", "channels": ["Instagram"], "constraints": ["No claims"]}


def test_api_rejects_missing_or_wrong_password(client):
    assert client.post("/api/runs", json=BRIEF).status_code == 401
    assert client.post("/api/runs", json=BRIEF, headers={"X-Studio-Password": "nope"}).status_code == 401
    assert client.get("/api/runs").status_code == 401


def test_run_completes_and_returns_summary(client):
    res = client.post("/api/runs", json=BRIEF, headers=AUTH)
    assert res.status_code == 202
    run = _wait(client, res.json()["id"])
    assert run["status"] == "approved"
    assert run["result"]["verdict"] == "APPROVED"
    assert run["result"]["variants"][0]["style"] == "inspirational"
    assert "b64" not in str(run["result"])  # image bytes never reach the UI


def test_image_url_points_at_served_file(client, tmp_path):
    run = _wait(client, client.post("/api/runs", json=BRIEF, headers=AUTH).json()["id"])
    assert run["result"]["images"]["inspirational"]["url"] == "/files/campaigns/a.webp"


def test_daily_cap_blocks_extra_runs(client):
    assert client.post("/api/runs", json=BRIEF, headers=AUTH).status_code == 202
    assert client.post("/api/runs", json=BRIEF, headers=AUTH).status_code == 202
    res = client.post("/api/runs", json=BRIEF, headers=AUTH)
    assert res.status_code == 429


def test_invalid_brief_is_rejected(client):
    assert client.post("/api/runs", json={"product": ""}, headers=AUTH).status_code == 422


def test_run_id_must_look_like_an_id(client):
    assert client.get("/api/runs/../../etc", headers=AUTH).status_code in (404, 422)
    assert client.get("/api/runs/doesnotexist", headers=AUTH).status_code == 404


def test_files_endpoint_blocks_path_traversal(client, tmp_path):
    (tmp_path / "secret.txt").write_text("nope")
    assert client.get("/files/../secret.txt").status_code == 404
    assert client.get("/files/missing.webp").status_code == 404


def test_index_page_is_served(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "Creative Studio" in res.text


def test_runner_error_is_reported_not_raised(tmp_path):
    out = tmp_path / "output"
    out.mkdir()

    def boom(brief, on_step=None):
        raise RuntimeError("upstream exploded")

    client = TestClient(create_app(password=PASSWORD, output_dir=out, run_campaign=boom))
    run = _wait(client, client.post("/api/runs", json=BRIEF, headers=AUTH).json()["id"])
    assert run["status"] == "error"
    assert "upstream exploded" in run["error"]


def test_open_mode_needs_no_password(tmp_path):
    out = tmp_path / "output"
    out.mkdir()
    client = TestClient(create_app(password=None, output_dir=out, run_campaign=lambda b, on_step=None: fake_run({**b, "_out": out})))
    res = client.post("/api/runs", json=BRIEF)
    assert res.status_code == 202
    assert _wait(client, res.json()["id"])["status"] == "approved"


def test_progress_steps_are_recorded(client):
    run = _wait(client, client.post("/api/runs", json=BRIEF, headers=AUTH).json()["id"])
    assert run["stages"] == ["strategist", "copywriter"]


def test_delete_removes_run_and_its_images(client, tmp_path):
    run_id = _wait(client, client.post("/api/runs", json=BRIEF, headers=AUTH).json()["id"])["id"]
    assets = tmp_path / "output" / "campaigns" / f"cmp-{run_id}"
    assets.mkdir(parents=True)
    (assets / "a.webp").write_bytes(b"x")
    assert client.delete(f"/api/runs/{run_id}", headers=AUTH).status_code == 200
    assert client.get(f"/api/runs/{run_id}", headers=AUTH).status_code == 404
    assert not assets.exists()


def test_delete_rejects_bad_id_and_missing_run(client):
    assert client.delete("/api/runs/nothere", headers=AUTH).status_code == 404
    assert client.delete("/api/runs/aaaaaaaaaaaa", headers=AUTH).status_code == 404


def test_check_bind_allows_localhost_without_password():
    from studio.web import check_bind
    check_bind("127.0.0.1", None)
    check_bind("localhost", None)


def test_check_bind_refuses_public_host_without_password():
    from studio.web import check_bind
    with pytest.raises(ValueError):
        check_bind("0.0.0.0", None)


def test_check_bind_allows_public_host_with_password():
    from studio.web import check_bind
    check_bind("0.0.0.0", "a-password")


def test_review_saves_decision_and_ratings(tmp_path):
    out = tmp_path / "output"
    out.mkdir()
    posted = {}

    def on_review(cid, approved, ratings):
        posted.update(cid=cid, approved=approved, ratings=ratings)
        return True

    app = create_app(password=PASSWORD, output_dir=out,
                     run_campaign=lambda b, on_step=None: fake_run({**b, "_out": out}), on_review=on_review)
    client = TestClient(app)
    run_id = _wait(client, client.post("/api/runs", json=BRIEF, headers=AUTH).json()["id"])["id"]
    res = client.post(f"/api/runs/{run_id}/review", headers=AUTH,
                      json={"decision": "approve", "ratings": {"inspirational": 4}})
    assert res.status_code == 200
    assert posted == {"cid": f"cmp-{run_id}", "approved": True, "ratings": {"inspirational": 4}}
    assert client.get(f"/api/runs/{run_id}", headers=AUTH).json()["review"]["decision"] == "approve"


def test_review_rejects_bad_ratings(client):
    run_id = _wait(client, client.post("/api/runs", json=BRIEF, headers=AUTH).json()["id"])["id"]
    bad = client.post(f"/api/runs/{run_id}/review", headers=AUTH,
                      json={"decision": "approve", "ratings": {"inspirational": 9}})
    assert bad.status_code == 422


def test_cancel_stops_run_between_steps(tmp_path):
    import threading
    out = tmp_path / "output"
    out.mkdir()
    gate = threading.Event()

    def slow(brief, on_step=None):
        on_step("strategist")
        gate.wait(5)
        on_step("copywriter")  # cancel is checked here
        return fake_run({**brief, "_out": out})

    client = TestClient(create_app(password=None, output_dir=out, run_campaign=slow))
    run_id = client.post("/api/runs", json=BRIEF).json()["id"]
    for _ in range(100):
        if client.get(f"/api/runs/{run_id}").json()["stages"] == ["strategist"]:
            break
        time.sleep(0.02)
    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 200
    gate.set()
    run = _wait_open(client, run_id)
    assert run["status"] == "cancelled"


def _wait_open(client, run_id):
    for _ in range(200):
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] not in ("queued", "running"):
            return run
        time.sleep(0.02)
    raise AssertionError("run did not finish")


def test_queued_runs_wait_for_a_slot(tmp_path):
    import threading
    out = tmp_path / "output"
    out.mkdir()
    release = threading.Event()
    started = []

    def blocking(brief, on_step=None):
        started.append(brief["campaign_id"])
        release.wait(5)
        return fake_run({**brief, "_out": out})

    client = TestClient(create_app(password=None, output_dir=out, run_campaign=blocking, max_concurrent=1))
    first = client.post("/api/runs", json=BRIEF).json()["id"]
    second = client.post("/api/runs", json=BRIEF).json()["id"]
    time.sleep(0.2)
    assert client.get(f"/api/runs/{second}").json()["status"] == "queued"
    assert len(started) == 1
    release.set()
    assert _wait_open(client, first)["status"] == "approved"
    assert _wait_open(client, second)["status"] == "approved"


def test_restart_marks_active_runs_interrupted(tmp_path):
    out = tmp_path / "output"
    runs = out / "runs"
    runs.mkdir(parents=True)
    (runs / "aaaaaaaaaaaa.json").write_text(json.dumps({"id": "aaaaaaaaaaaa", "status": "running", "brief": {}}))
    client = TestClient(create_app(password=None, output_dir=out, run_campaign=lambda b, on_step=None: {}))
    assert client.get("/api/runs/aaaaaaaaaaaa").json()["status"] == "interrupted"


def test_approval_writes_tasks_once(tmp_path):
    out = tmp_path / "output"
    out.mkdir()
    written = []

    def on_approve(cid, timeline):
        written.append((cid, len(timeline)))
        return "tasks://written"

    app = create_app(password=None, output_dir=out,
                     run_campaign=lambda b, on_step=None: fake_run({**b, "_out": out}), on_approve=on_approve)
    client = TestClient(app)
    run_id = _wait_open(client, client.post("/api/runs", json=BRIEF).json()["id"])["id"]
    client.post(f"/api/runs/{run_id}/review", json={"decision": "reject"})
    assert written == []  # rejecting writes nothing
    client.post(f"/api/runs/{run_id}/review", json={"decision": "approve"})
    client.post(f"/api/runs/{run_id}/review", json={"decision": "approve"})
    assert written == [(f"cmp-{run_id}", 1)]  # a second approval does not duplicate tasks
    run = client.get(f"/api/runs/{run_id}").json()
    assert run["result"]["tasks"] == ["tasks://written"]


def test_approval_records_task_failure(tmp_path):
    out = tmp_path / "output"
    out.mkdir()

    def broken(cid, timeline):
        raise RuntimeError("notion down")

    app = create_app(password=None, output_dir=out,
                     run_campaign=lambda b, on_step=None: fake_run({**b, "_out": out}), on_approve=broken)
    client = TestClient(app)
    run_id = _wait_open(client, client.post("/api/runs", json=BRIEF).json()["id"])["id"]
    res = client.post(f"/api/runs/{run_id}/review", json={"decision": "approve"}).json()
    assert "notion down" in res["tasks_error"]


def test_concurrent_approvals_write_tasks_once(tmp_path):
    import threading
    out = tmp_path / "output"
    out.mkdir()
    calls = []
    gate = threading.Barrier(2)

    def slow_write(cid, timeline):
        calls.append(cid)
        time.sleep(0.2)
        return "tasks://once"

    app = create_app(password=None, output_dir=out,
                     run_campaign=lambda b, on_step=None: fake_run({**b, "_out": out}), on_approve=slow_write)
    client = TestClient(app)
    run_id = _wait_open(client, client.post("/api/runs", json=BRIEF).json()["id"])["id"]

    def approve():
        gate.wait()
        client.post(f"/api/runs/{run_id}/review", json={"decision": "approve"})

    threads = [threading.Thread(target=approve) for _ in range(2)]
    for t in threads: t.start()
    for t in threads: t.join()
    assert len(calls) == 1


def test_later_review_keeps_task_record(tmp_path):
    out = tmp_path / "output"
    out.mkdir()
    app = create_app(password=None, output_dir=out,
                     run_campaign=lambda b, on_step=None: fake_run({**b, "_out": out}),
                     on_approve=lambda cid, tl: "tasks://kept")
    client = TestClient(app)
    run_id = _wait_open(client, client.post("/api/runs", json=BRIEF).json()["id"])["id"]
    client.post(f"/api/runs/{run_id}/review", json={"decision": "approve"})
    client.post(f"/api/runs/{run_id}/review", json={"decision": "approve", "ratings": {"inspirational": 5}})
    review = client.get(f"/api/runs/{run_id}").json()["review"]
    assert review["tasks"] == "tasks://kept"
