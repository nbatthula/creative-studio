"""Web UI backend: queue campaigns, track progress, cancel, collect human review, serve images.

If a password is configured, every /api route needs it in the X-Studio-Password
header. With no password, the API is open (fine when bound to localhost).

Campaigns run in background threads, at most `max_concurrent` at a time. Each
run is saved as JSON under <output_dir>/runs. Runs that were queued or running
when the server stopped are marked "interrupted" at startup.
"""

from __future__ import annotations

import datetime as dt
import hmac
import json
import logging
import os
import re
import shutil
import threading
import uuid
from datetime import date
from pathlib import Path
from typing import Any, Callable, Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .schemas import STYLES

log = logging.getLogger("studio.web")
STATIC_DIR = Path(__file__).parent / "static"
RUN_ID = re.compile(r"^[a-f0-9]{12}$")
ACTIVE = ("queued", "running")


class RunCancelled(Exception):
    """Raised between agent steps when a user cancels a run."""


class BriefIn(BaseModel):
    product: str = Field(min_length=1, max_length=200)
    goal: str = Field(default="", max_length=1000)
    target_audience: str = Field(default="", max_length=1000)
    tone: str = Field(default="", max_length=200)
    channels: list[str] = Field(default_factory=list, max_length=10)
    constraints: list[str] = Field(default_factory=list, max_length=20)
    launch_date: date | None = None


class ReviewIn(BaseModel):
    decision: Literal["approve", "reject"]
    ratings: dict[str, int] = Field(default_factory=dict, description="Style -> 1 to 5")


class RunStore:
    """File-backed run records. All writes go through one lock, so updates can't overwrite each other."""

    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def _path(self, run_id: str) -> Path:
        return self.root / f"{run_id}.json"

    def get(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            path = self._path(run_id)
            return json.loads(path.read_text()) if path.exists() else None

    def save(self, run: dict[str, Any]) -> None:
        # Write to a temp file, then swap it in, so a reader never sees half a file.
        with self._lock:
            path = self._path(run["id"])
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(run, indent=2))
            os.replace(tmp, path)

    def update(self, run_id: str, **fields: Any) -> dict[str, Any] | None:
        with self._lock:
            run = self.get(run_id)
            if run is None:
                return None
            run.update(fields)
            self.save(run)
            return run

    def remove(self, run_id: str) -> None:
        with self._lock:
            self._path(run_id).unlink(missing_ok=True)

    def list(self, limit: int = 20) -> list[dict[str, Any]]:
        files = sorted(self.root.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        return [json.loads(p.read_text()) for p in files[:limit]]

    def runs_today(self) -> int:
        today = dt.datetime.now(dt.timezone.utc).date().isoformat()
        return sum(1 for r in self.list(limit=10_000) if r.get("created_at", "")[:10] == today)


def summarize(final: dict[str, Any], output_dir: Path) -> dict[str, Any]:
    """Reduce a graph's final state to what the UI shows. Drops image bytes."""
    base = output_dir.resolve()

    def served(uri: str) -> str:
        try:
            return "/files/" + Path(uri).resolve().relative_to(base).as_posix()
        except ValueError:
            return uri  # e.g. an S3 URI; the UI shows it as text

    critique = final.get("critique") or {}
    return {
        "status": final.get("status"),
        "verdict": final.get("verdict"),
        "revisions": final.get("revisions", 0),
        "variants": (final.get("copy") or {}).get("variants", []),
        "images": {style: {"url": served(img["uri"])} for style, img in (final.get("images") or {}).items()},
        "critique": {
            k: critique.get(k)
            for k in ("copy_scores", "image_scores", "copy_feedback", "design_feedback", "compliance_flags")
        },
        "tasks": final.get("tasks", []),
        "timeline": final.get("timeline", []),
    }


LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def check_bind(host: str, password: str | None) -> None:
    """Refuse to serve beyond localhost without a password, since the app spends API credits."""
    if host not in LOCAL_HOSTS and not password:
        raise ValueError(
            f"Refusing to bind to {host} without a password. "
            "Set STUDIO_UI_PASSWORD, or keep the host at 127.0.0.1."
        )


def create_app(
    *,
    password: str | None,
    output_dir: Path,
    run_campaign: Callable[..., dict[str, Any]],
    daily_cap: int = 5,
    runs_dir: Path | None = None,
    max_concurrent: int = 2,
    on_review: Callable[[str, bool, dict[str, int] | None], bool] | None = None,
    on_approve: Callable[[str, list[dict[str, Any]]], str] | None = None,
) -> FastAPI:
    store = RunStore(runs_dir or output_dir / "runs")
    slots = threading.BoundedSemaphore(max(1, max_concurrent))
    app = FastAPI(title="Creative Studio")

    # A run that was queued or running when the server stopped can't finish. Mark it.
    for old in store.list(limit=10_000):
        if old.get("status") in ACTIVE:
            store.update(old["id"], status="interrupted", error="The server restarted during this campaign.")

    def require_password(x_studio_password: str | None = Header(default=None)) -> None:
        if password is None:  # open mode: no password configured
            return
        if not x_studio_password or not hmac.compare_digest(x_studio_password, password):
            raise HTTPException(status_code=401, detail="Wrong or missing password")

    def _work(run_id: str, brief: dict[str, Any]) -> None:
        with slots:  # wait here while other campaigns use the slots
            current = store.get(run_id) or {}
            if current.get("cancel_requested"):
                store.update(run_id, status="cancelled")
                return
            store.update(run_id, status="running", stages=[])

            def on_step(node: str) -> None:
                # Called after each agent finishes. Checking here is the only cancel point.
                latest = store.get(run_id) or {}
                if latest.get("cancel_requested"):
                    raise RunCancelled()
                latest.setdefault("stages", []).append(node)
                store.save(latest)

            try:
                final = run_campaign({**brief, "campaign_id": f"cmp-{run_id}"}, on_step)
                store.update(run_id, status=final.get("status") or "unknown",
                             result=summarize(final, output_dir))
            except RunCancelled:
                store.update(run_id, status="cancelled")
            except Exception as exc:  # shown in the UI; the full traceback stays in the server log
                log.exception("Campaign %s failed", run_id)
                store.update(run_id, status="error", error=f"{type(exc).__name__}: {exc}")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.post("/api/runs", status_code=202, dependencies=[Depends(require_password)])
    def start_run(body: BriefIn) -> dict[str, str]:
        if store.runs_today() >= daily_cap:
            raise HTTPException(status_code=429, detail=f"Daily limit of {daily_cap} campaigns reached")
        brief = body.model_dump(mode="json")
        run = {
            "id": uuid.uuid4().hex[:12],
            "created_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "status": "queued",
            "stages": [],
            "brief": brief,
        }
        store.save(run)
        threading.Thread(target=_work, args=(run["id"], brief), daemon=True).start()
        return {"id": run["id"], "status": "queued"}

    @app.get("/api/runs", dependencies=[Depends(require_password)])
    def list_runs() -> list[dict[str, Any]]:
        return [
            {"id": r["id"], "created_at": r.get("created_at"), "status": r.get("status"),
             "product": (r.get("brief") or {}).get("product"), "stages": r.get("stages", []),
             "review": (r.get("review") or {}).get("decision")}
            for r in store.list()
        ]

    def _valid_run(run_id: str) -> dict[str, Any]:
        run = store.get(run_id) if RUN_ID.match(run_id) else None
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        return run

    @app.get("/api/runs/{run_id}", dependencies=[Depends(require_password)])
    def get_run(run_id: str) -> dict[str, Any]:
        return _valid_run(run_id)

    @app.post("/api/runs/{run_id}/cancel", dependencies=[Depends(require_password)])
    def cancel_run(run_id: str) -> dict[str, Any]:
        run = _valid_run(run_id)
        if run.get("status") not in ACTIVE:
            raise HTTPException(status_code=409, detail="Only queued or running campaigns can be cancelled")
        store.update(run_id, cancel_requested=True)
        return {"id": run_id, "cancelling": True}

    review_lock = threading.Lock()  # one review at a time, so approvals can't race

    @app.post("/api/runs/{run_id}/review", dependencies=[Depends(require_password)])
    def review_run(run_id: str, body: ReviewIn) -> dict[str, Any]:
        run = _valid_run(run_id)
        if run.get("status") not in ("approved", "unapproved"):
            raise HTTPException(status_code=409, detail="Only finished campaigns can be reviewed")
        bad = [k for k in body.ratings if k not in STYLES] + [
            k for k, v in body.ratings.items() if not 1 <= v <= 5]
        if bad:
            raise HTTPException(status_code=422, detail=f"Ratings must be 1 to 5 for styles {list(STYLES)}")

        with review_lock:
            run = store.get(run_id) or run
            prior = run.get("review") or {}
            review = {
                "decision": body.decision,
                "ratings": body.ratings,
                "reviewed_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "posted_to_langsmith": False,
            }
            # Keep the task outcome from earlier reviews, so a later save can't erase it.
            for key in ("tasks", "tasks_error"):
                if key in prior and key not in review:
                    review[key] = prior[key]

            if on_review is not None:
                try:
                    review["posted_to_langsmith"] = bool(
                        on_review(f"cmp-{run_id}", body.decision == "approve", body.ratings or None))
                except Exception as exc:  # the review is still saved locally
                    log.warning("LangSmith feedback failed for %s: %s", run_id, exc)
                if not review["posted_to_langsmith"]:
                    review["langsmith_note"] = "No LangSmith trace found yet. Submit the review again to retry."

            # Launch tasks are written only on approval, and only once per campaign.
            result = run.get("result") or {}
            if body.decision == "approve" and on_approve is not None and not prior.get("tasks"):
                try:
                    review["tasks"] = on_approve(f"cmp-{run_id}", result.get("timeline", []))
                    review.pop("tasks_error", None)
                    result["tasks"] = [review["tasks"]]
                except Exception as exc:  # shown to the user; approval itself is still saved
                    log.exception("Writing tasks failed for %s", run_id)
                    review["tasks_error"] = f"{type(exc).__name__}: {exc}"
            store.update(run_id, review=review, result=result)
            return review

    @app.delete("/api/runs/{run_id}", dependencies=[Depends(require_password)])
    def delete_run(run_id: str) -> dict[str, bool]:
        run = _valid_run(run_id)
        if run.get("status") in ACTIVE:
            raise HTTPException(status_code=409, detail="Cancel or wait for this campaign before deleting it")
        store.remove(run_id)
        # Remove the campaign's images too, but only inside output_dir.
        assets = (output_dir / "campaigns" / f"cmp-{run_id}").resolve()
        if assets.is_relative_to(output_dir.resolve()) and assets.is_dir():
            shutil.rmtree(assets)
        return {"deleted": True}

    @app.get("/files/{path:path}")
    def files(path: str) -> FileResponse:
        # Image URLs are loaded by <img> tags, which cannot send the password header.
        # Access is limited to files inside output_dir, and paths include random run IDs.
        base = output_dir.resolve()
        target = (base / path).resolve()
        if not target.is_relative_to(base) or not target.is_file():
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(target)

    return app
