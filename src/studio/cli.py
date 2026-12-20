from __future__ import annotations

import argparse
import json
import os
import uuid
from pathlib import Path
from typing import Callable

from .agents import Deps
from .config import Settings, load_settings
from .deps import (
    LocalAssetStore,
    LocalJsonTaskSink,
    NotionTaskSink,
    S3AssetStore,
    OpenAICompatibleImageGenerator,
)
from .budget import check_budget
from .graph import build_graph
from .llm import get_chat_model


def build_deps(settings: Settings) -> Deps:
    if not settings.image_api_key:
        raise SystemExit("OPENROUTER_API_KEY is not set (needed for image generation)")
    assets = LocalAssetStore(settings.output_dir)
    if settings.s3_bucket:
        import boto3

        assets = S3AssetStore(boto3.Session(region_name=settings.region).client("s3"), settings.s3_bucket)
    return Deps(
        llm=get_chat_model(settings),
        images=OpenAICompatibleImageGenerator(
            settings.image_api_key,
            settings.image_model_id,
            base_url=settings.image_base_url,
            path=settings.image_api_path,
        ),
        assets=assets,
        tasks=build_task_sink(settings),
        settings=settings,
    )


def build_task_sink(settings: Settings):
    """Notion when configured, otherwise a local JSON file."""
    if settings.notion_token and settings.notion_database_id:
        return NotionTaskSink(settings.notion_token, settings.notion_database_id)
    return LocalJsonTaskSink(settings.tasks_path)


def write_tasks(campaign_id: str, timeline: list[dict], settings: Settings | None = None) -> str:
    """Write a campaign's launch tasks. Called only after approval, or explicitly from the CLI."""
    if not timeline:
        return "no tasks in the plan"
    settings = settings or load_settings()
    return build_task_sink(settings).create_tasks(campaign_id, timeline)


def _summary(final: dict) -> str:
    lines = [
        f"Campaign: {final['brief'].get('campaign_id')}",
        f"Status: {final.get('status')}  verdict: {final.get('verdict')}  revisions: {final.get('revisions', 0)}",
    ]
    crit = final.get("critique") or {}
    if crit:
        lines.append(f"Copy scores: {crit.get('copy_scores')}")
        lines.append(f"Image scores: {crit.get('image_scores')}")
    for v in (final.get("copy") or {}).get("variants", []):
        lines.append(f"\n[{v['style']}] {v['caption']}\n  {' '.join(v['hashtags'])}")
    for style, img in (final.get("images") or {}).items():
        lines.append(f"Image {style}: {img['uri']}")
    for location in final.get("tasks", []):
        lines.append(f"Tasks: {location}")
    if not final.get("tasks") and final.get("timeline"):
        lines.append(f"Launch plan: {len(final['timeline'])} tasks, written after approval in the UI "
                     "(or use --write-tasks).")
    return "\n".join(lines)


def run_campaign(
    brief: dict,
    settings: Settings | None = None,
    on_step: Callable[[str], None] | None = None,
) -> dict:
    """Run the full graph for one brief and return the final state.

    on_step is called with the agent name each time an agent finishes, so the
    UI can show live progress. LangSmith tracing is automatic when
    LANGSMITH_TRACING=true; the run is tagged with the campaign ID.
    """
    settings = settings or load_settings()
    check_budget(settings.llm_api_key, settings.min_credit_usd)  # raises BudgetError if credit is low
    graph = build_graph(build_deps(settings))
    campaign_id = brief.get("campaign_id", "campaign")
    config = {
        "run_name": f"campaign {campaign_id}",
        "tags": ["creative-studio", brief.get("product", "product")[:60]],
        "metadata": {"campaign_id": campaign_id, "product": brief.get("product")},
    }
    state: dict = {"brief": brief, "revisions": 0, "status": "running"}
    for update in graph.stream(state, config=config, stream_mode="updates"):
        for node, output in update.items():
            state.update(output or {})
            if on_step:
                on_step(node)
    return state


def configure_langsmith() -> None:
    """Default the LangSmith project name. Tracing itself is switched on by LANGSMITH_TRACING."""
    os.environ.setdefault("LANGSMITH_PROJECT", "creative-studio")


def main(argv: list[str] | None = None) -> None:
    from dotenv import load_dotenv

    load_dotenv()  # reads .env from the current folder, if present
    configure_langsmith()
    parser = argparse.ArgumentParser(prog="studio")
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="Run a campaign from a brief JSON file")
    run.add_argument("--brief", required=True, type=Path)
    run.add_argument("--write-tasks", action="store_true",
                     help="Write launch tasks now. Without this flag, tasks wait for approval in the UI.")
    serve = sub.add_parser("serve", help="Start the web UI on your machine")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)

    if args.cmd == "serve":
        serve_ui(args.port)
        return

    brief = json.loads(args.brief.read_text())
    brief.setdefault("campaign_id", f"cmp-{uuid.uuid4().hex[:8]}")
    final = run_campaign(brief)
    if args.write_tasks:
        final["tasks"] = [write_tasks(brief["campaign_id"], final.get("timeline", []))]
    print(_summary(final))


def serve_ui(port: int) -> None:
    import uvicorn

    from .feedback import post_review_feedback
    from .web import check_bind, create_app

    settings = load_settings()
    host = os.getenv("STUDIO_UI_HOST", "127.0.0.1")
    try:
        check_bind(host, settings.ui_password)
    except ValueError as exc:
        raise SystemExit(str(exc))
    if not settings.llm_api_key or not settings.image_api_key:
        raise SystemExit("OPENROUTER_API_KEY is not set.")
    app = create_app(
        password=settings.ui_password,  # None means open mode
        output_dir=Path(settings.output_dir),
        run_campaign=lambda brief, on_step=None: run_campaign(brief, settings, on_step),
        daily_cap=settings.daily_run_cap,
        max_concurrent=settings.max_concurrent_runs,
        on_review=post_review_feedback,
        on_approve=lambda cid, timeline: write_tasks(cid, timeline, settings),
    )
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
