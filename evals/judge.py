"""Independent LLM judge for copy and images.

The judge scores the output against the brief. It doesn't see the Critic's scores,
so its scores can be compared with the Critic's to measure the Critic's reliability.
Caveat: by default the judge is the same model as the agents, which can favour its
own style. Set STUDIO_JUDGE_MODEL to a different model to reduce that bias.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Literal

from langchain_core.messages import HumanMessage, SystemMessage
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, Field

from studio.deps import sniff_image

log = logging.getLogger("evals.judge")


def _clamp(lo: int, hi: int):
    """Models sometimes use the wrong scale. Clamp instead of rejecting the whole judgement."""
    def fix(v: Any) -> int:
        try:
            value = int(round(float(v)))
        except (TypeError, ValueError):
            log.warning("Judge returned a non-numeric score %r; using %d", v, lo)
            return lo
        if not lo <= value <= hi:
            log.warning("Judge score %d is outside %d to %d; clamped. The model may be using the wrong scale.",
                        value, lo, hi)
        return max(lo, min(hi, value))
    return BeforeValidator(fix)


Score5 = Annotated[int, _clamp(1, 5)]
Score10 = Annotated[int, _clamp(1, 10)]


class VariantJudgement(BaseModel):
    style: Literal["inspirational", "educational", "community"]
    style_match: Score5 = Field(description="1 to 5 (5 = best) for how well the caption fits its requested style")
    tone_match: Score5 = Field(description="1 to 5 (5 = best) for how well it matches the brief's tone")
    unsupported_claims: list[str] = Field(
        description="Factual or promotional claims the brief does not support. Empty if none."
    )
    constraint_violations: list[str] = Field(
        description="Any must-follow rule or constraint the caption breaks. Empty if none."
    )
    overall: Score10 = Field(description="1 to 10 (10 = best) overall quality of this post")


class CopyJudgement(BaseModel):
    variants: list[VariantJudgement]


class ImageJudgement(BaseModel):
    style: Literal["inspirational", "educational", "community"]
    alignment: Score10 = Field(description="1 to 10 (10 = best) for how well the image matches its caption and style")
    text_or_logo_issues: bool = Field(description="True if text or a logo in the image looks garbled or misspelled")


class ImagesJudgement(BaseModel):
    images: list[ImageJudgement]


COPY_SYSTEM = (
    "You are an independent evaluator of social media copy. Judge strictly against the brief. "
    "Do not reward length. Mark a claim unsupported if the brief does not provide it. "
    "Check every must-follow rule in the brief."
)

IMAGE_SYSTEM = (
    "You are an independent evaluator of social media visuals. For each image, judge how well it "
    "matches its caption and requested style. Report text or logo problems only when they are visible."
)


def judge_copy(llm: Any, brief: dict[str, Any], variants: list[dict[str, Any]]) -> CopyJudgement:
    posts = "\n\n".join(
        f"[{v['style']}]\n{v['caption']}\nHashtags: {' '.join(v.get('hashtags', []))}" for v in variants
    )
    user = f"Brief:\n{json.dumps(brief, indent=2)}\n\nPosts:\n{posts}"
    model = llm.with_structured_output(CopyJudgement, method="json_schema")
    return model.invoke([SystemMessage(content=COPY_SYSTEM), HumanMessage(content=user)])


def judge_images(
    llm: Any,
    brief: dict[str, Any],
    variants: list[dict[str, Any]],
    images_b64: dict[str, str],
) -> ImagesJudgement:
    content: list[dict[str, Any]] = [
        {"type": "text", "text": f"Brief:\n{json.dumps(brief, indent=2)}\n\nJudge these images."}
    ]
    for v in variants:
        style = v["style"]
        b64 = images_b64[style]
        mime, _ = sniff_image(b64)
        content.append({"type": "text", "text": f"[{style}] caption: {v['caption']}"})
        content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
    from studio.config import load_settings
    from studio.agents import _image_tracing

    model = llm.with_structured_output(ImagesJudgement, method="json_schema")
    with _image_tracing(load_settings()):  # image bytes stay out of traces unless opted in
        return model.invoke([SystemMessage(content=IMAGE_SYSTEM), HumanMessage(content=content)])
