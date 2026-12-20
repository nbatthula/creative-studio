"""Specialist agent nodes. Each takes (deps, state) and returns a partial state update."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langsmith import traceable, tracing_context

from .compliance import find_violations

from .config import Settings
from .deps import AssetStore, ImageGenerator, TaskSink, sniff_image
from .schemas import STYLES, CopySet, Critique, Strategy, Timeline


@dataclass
class Deps:
    llm: Any  # any chat model with with_structured_output (ChatBedrockConverse in prod)
    images: ImageGenerator
    assets: AssetStore
    tasks: TaskSink
    settings: Settings


STRATEGIST_SYSTEM = (
    "You are a brand strategist. From the campaign brief, define the target audience, "
    "three plausible competitors with their positioning, current social media trends relevant "
    "to the audience, and a one-sentence brand positioning. Mark uncertain facts as assumptions."
)

COPYWRITER_SYSTEM = (
    "You are a social media copywriter. Write exactly three post variants: "
    "'inspirational', 'educational', and 'community'. Each has a caption (under 2000 characters), "
    "3-6 hashtags, and an image_prompt describing a visual for the image generator. "
    "Match the brand positioning. If feedback is provided, revise to address it.\n"
    "Rules: state only features, warranties, numbers, and facts that appear in the brief or strategy. "
    "Do not invent statistics, awards, testimonials, certifications, or prices. "
    "Do not make medical, financial, or absolute claims (no 'cures', 'treats', 'guaranteed', 'the only', '#1'). "
    "Image prompts must not ask for logos, brand names, or text inside the image."
)

CRITIC_SYSTEM = (
    "You are a demanding creative critic. Score each caption and each image from 1 to 10 for "
    "brand fit, tone, clarity, and how well the visual matches the caption and the requested style. "
    "Use keys 'inspirational', 'educational', 'community' in copy_scores and image_scores. "
    "Score down any claim the brief does not support, and name that claim in copy_feedback. "
    "Give concrete, actionable feedback to the copywriter (copy_feedback) and the designer "
    "(design_feedback). Leave a feedback field empty if that part needs no changes."
)

PM_SYSTEM = (
    "You are a project manager. Turn the approved campaign into a short launch timeline of "
    "5-8 tasks with owner and days_from_start (integer offset from launch day, negative for prep)."
)


def _parse_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _image_tracing(settings: Settings):
    """Context that switches tracing off for calls that carry image bytes, unless STUDIO_TRACE_IMAGES is on."""
    return tracing_context(enabled=True) if settings.trace_images else tracing_context(enabled=False)


def _ask(llm: Any, schema: type, system: str, user: str, run_name: str) -> Any:
    model = llm.with_structured_output(schema, method="json_schema")
    return model.invoke(
        [SystemMessage(content=system), HumanMessage(content=user)],
        config={"run_name": run_name},
    )


def _omit_image(outputs: Any) -> dict[str, str]:
    """Keep base64 image bytes out of LangSmith traces; the file path is kept elsewhere."""
    return {"image": "<PNG omitted from trace>"}


@traceable(name="Designer: render image", run_type="tool", process_outputs=_omit_image)
def _render_image(images: Any, prompt: str) -> str:
    return images.generate(prompt)


def strategist(deps: Deps, state: dict[str, Any]) -> dict[str, Any]:
    strategy = _ask(
        deps.llm,
        Strategy,
        STRATEGIST_SYSTEM,
        f"Campaign brief:\n{json.dumps(state['brief'], indent=2)}",
        run_name="Strategist: research audience",
    )
    return {"strategy": strategy.model_dump(), "status": "running", "revisions": 0}


def copywriter(deps: Deps, state: dict[str, Any]) -> dict[str, Any]:
    parts = [
        f"Campaign brief:\n{json.dumps(state['brief'], indent=2)}",
        f"Strategy:\n{json.dumps(state['strategy'], indent=2)}",
    ]
    critique = state.get("critique") or {}
    if state.get("copy") and critique.get("copy_feedback"):
        parts.append(f"Your previous copy:\n{json.dumps(state['copy'], indent=2)}")
        parts.append(f"Critic feedback to address:\n{critique['copy_feedback']}")
    copy = _ask(
        deps.llm, CopySet, COPYWRITER_SYSTEM, "\n\n".join(parts),
        run_name="Copywriter: write three posts",
    )
    return {"copy": copy.model_dump()}


def designer(deps: Deps, state: dict[str, Any]) -> dict[str, Any]:
    campaign_id = state["brief"].get("campaign_id", "campaign")
    revision = state.get("revisions", 0)
    critique = state.get("critique") or {}
    design_note = critique.get("design_feedback") if revision else None
    positioning = state["strategy"].get("positioning", "")

    images: dict[str, dict[str, str]] = {}
    for variant in state["copy"]["variants"]:
        prompt = variant["image_prompt"]
        if design_note:
            prompt = f"{design_note}. {prompt}"
        prompt = f"{prompt}. Brand: {positioning}. No logos, text, or watermarks."
        b64 = _render_image(deps.images, prompt)
        ext = sniff_image(b64)[1]
        key = f"campaigns/{campaign_id}/rev{revision}/{variant['style']}.{ext}"
        # Only the path goes into state and traces; the critic reads the bytes from storage.
        images[variant["style"]] = {"uri": deps.assets.put_png(key, b64)}
    return {"images": images}


def critic(deps: Deps, state: dict[str, Any]) -> dict[str, Any]:
    content: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": (
                "Evaluate these assets against the brief and strategy.\n\n"
                f"Brief:\n{json.dumps(state['brief'], indent=2)}\n\n"
                f"Strategy:\n{json.dumps(state['strategy'], indent=2)}\n\n"
                + "\n".join(
                    f"[{v['style']}] caption: {v['caption']}\nhashtags: {' '.join(v['hashtags'])}"
                    for v in state["copy"]["variants"]
                )
            ),
        }
    ]
    for style in STYLES:
        content.append({"type": "text", "text": f"Image for the '{style}' post:"})
        b64 = deps.assets.read_b64(state["images"][style]["uri"])
        mime, _ = sniff_image(b64)
        content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})

    model = deps.llm.with_structured_output(Critique, method="json_schema")
    with _image_tracing(deps.settings):
        crit = model.invoke(
            [SystemMessage(content=CRITIC_SYSTEM), HumanMessage(content=content)],
            config={"run_name": "Critic: score and gate"},
        )

    # The gate is enforced in code, not by trusting the model's verdict.
    copy_map = {x.style: x.score for x in crit.copy_scores}
    image_map = {x.style: x.score for x in crit.image_scores}
    missing = [s for s in STYLES if s not in copy_map or s not in image_map]
    scores = [*copy_map.values(), *image_map.values()]
    approved = not missing and bool(scores) and min(scores) >= deps.settings.pass_score

    # Claims check in code: any flagged phrase blocks approval, whatever the scores say.
    flags = [f"{v['style']}: {hit}" for v in state["copy"]["variants"] for hit in find_violations(v["caption"])]
    copy_feedback = crit.copy_feedback
    if flags:
        approved = False
        note = "Remove these phrases unless the brief supports them: " + "; ".join(flags)
        copy_feedback = f"{copy_feedback} {note}".strip()
    verdict = "APPROVED" if approved else "NEEDS_REVISION"

    revisions = state.get("revisions", 0) + (0 if approved else 1)
    update: dict[str, Any] = {
        "critique": {
            "copy_scores": copy_map,
            "image_scores": image_map,
            "copy_feedback": copy_feedback,
            "design_feedback": crit.design_feedback,
            "compliance_flags": flags,
            "verdict": verdict,
        },
        "verdict": verdict,
        "revisions": revisions,
    }
    if not approved and revisions >= deps.settings.max_revisions:
        update["status"] = "unapproved"
    return update


def pm(deps: Deps, state: dict[str, Any]) -> dict[str, Any]:
    timeline = _ask(
        deps.llm,
        Timeline,
        PM_SYSTEM,
        f"Brief:\n{json.dumps(state['brief'], indent=2)}\n\n"
        f"Approved copy:\n{json.dumps(state['copy'], indent=2)}",
        run_name="PM: build launch timeline",
    )
    launch = _parse_date(state["brief"].get("launch_date"))
    tasks = []
    for t in timeline.tasks:
        item = t.model_dump()
        if launch:
            item["due"] = (launch + timedelta(days=t.days_from_start)).isoformat()
        tasks.append(item)
    location = deps.tasks.create_tasks(state["brief"].get("campaign_id", "campaign"), tasks)
    return {"timeline": tasks, "tasks": [location], "status": "approved"}
