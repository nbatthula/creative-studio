from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

STYLES = ("inspirational", "educational", "community")
Style = Literal["inspirational", "educational", "community"]


class Strategy(BaseModel):
    audience: str
    competitors: list[str]
    trends: list[str]
    positioning: str


class CopyVariant(BaseModel):
    style: Style
    caption: str
    hashtags: list[str]
    image_prompt: str = Field(description="Visual description for the image generator")


class CopySet(BaseModel):
    variants: list[CopyVariant] = Field(min_length=3, max_length=3)


class StyleScore(BaseModel):
    style: Style
    score: int = Field(ge=1, le=10)


class Critique(BaseModel):
    # Lists, not dicts: structured output reliably fills a list of explicit items.
    copy_scores: list[StyleScore] = Field(description="One score 1-10 per style for each caption")
    image_scores: list[StyleScore] = Field(description="One score 1-10 per style for each image")
    copy_feedback: str = Field(default="", description="Actionable notes for the copywriter; empty if copy is fine")
    design_feedback: str = Field(default="", description="Actionable notes for the designer; empty if images are fine")


class Task(BaseModel):
    title: str
    owner: str
    days_from_start: int


class Timeline(BaseModel):
    tasks: list[Task]
