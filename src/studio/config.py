from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    region: str
    llm_model_id: str
    image_model_id: str
    s3_bucket: str | None
    pass_score: int
    max_revisions: int
    tasks_path: str
    output_dir: str
    notion_token: str | None = None
    notion_database_id: str | None = None
    image_api_key: str | None = None
    image_base_url: str = "https://openrouter.ai/api/v1"
    image_api_path: str = "/images"
    llm_api_key: str | None = None
    llm_base_url: str = "https://openrouter.ai/api/v1"
    ui_password: str | None = None
    daily_run_cap: int = 5
    trace_images: bool = False  # keep image bytes out of LangSmith traces unless you opt in
    min_credit_usd: float = 2.0  # stop starting campaigns below this OpenRouter balance
    max_concurrent_runs: int = 2


def load_settings() -> Settings:
    return Settings(
        ui_password=os.getenv("STUDIO_UI_PASSWORD") or None,
        trace_images=os.getenv("STUDIO_TRACE_IMAGES", "false").lower() == "true",
        min_credit_usd=float(os.getenv("STUDIO_MIN_CREDIT_USD", "2.0")),
        max_concurrent_runs=int(os.getenv("STUDIO_MAX_CONCURRENT_RUNS", "2")),
        daily_run_cap=int(os.getenv("STUDIO_DAILY_RUN_CAP", "5")),
        region=os.getenv("AWS_REGION", "us-east-1"),
        llm_model_id=os.getenv("STUDIO_LLM_MODEL_ID", "anthropic/claude-sonnet-5.5"),
        llm_api_key=os.getenv("OPENROUTER_API_KEY") or None,
        llm_base_url=os.getenv("STUDIO_LLM_BASE_URL", "https://openrouter.ai/api/v1"),
        image_model_id=os.getenv("STUDIO_IMAGE_MODEL_ID", "meta/muse-image-2"),
        image_api_key=os.getenv("OPENROUTER_API_KEY") or None,
        image_base_url=os.getenv("STUDIO_IMAGE_BASE_URL", "https://openrouter.ai/api/v1"),
        image_api_path=os.getenv("STUDIO_IMAGE_API_PATH", "/images"),
        s3_bucket=os.getenv("STUDIO_S3_BUCKET") or None,
        pass_score=int(os.getenv("STUDIO_PASS_SCORE", "7")),
        max_revisions=int(os.getenv("STUDIO_MAX_REVISIONS", "3")),
        tasks_path=os.getenv("STUDIO_TASKS_PATH", "campaign_tasks.json"),
        output_dir=os.getenv("STUDIO_OUTPUT_DIR", "output"),
        notion_token=os.getenv("NOTION_TOKEN") or None,
        notion_database_id=os.getenv("NOTION_TASKS_DATABASE_ID") or None,
    )
