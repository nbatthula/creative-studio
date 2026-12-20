"""Infrastructure adapters: image generation, asset storage, task sinks.

Each has a small Protocol so tests can inject fakes. Real AWS implementations
are at the top; local fallbacks let the pipeline run without S3 or Notion.
"""

from __future__ import annotations

import base64
import json
import random
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

GATEWAY_BASE_URL = "https://ai-gateway.vercel.sh/v1"
IMAGE_PROMPT_LIMIT = 4000


RETRY_STATUS = {429, 500, 502, 503, 504}


def post_with_retry(client: Any, url: str, *, attempts: int = 4, base_delay: float = 1.0, **kwargs: Any) -> Any:
    """POST with exponential backoff and jitter on rate limits, server errors, and network errors.

    Client errors such as 400 or 401 are returned at once, because retrying won't fix them.
    """
    import httpx

    last: Any = None
    for attempt in range(attempts):
        try:
            resp = client.post(url, **kwargs)
        except httpx.TransportError as exc:
            last = exc
        else:
            if resp.status_code not in RETRY_STATUS:
                return resp
            last = resp
        if attempt < attempts - 1:
            time.sleep(base_delay * (2 ** attempt) * (0.5 + random.random()))
    if isinstance(last, Exception):
        raise last
    return last  # still a retryable status after all attempts; the caller reports it


class ImageGenerator(Protocol):
    def generate(self, prompt: str) -> str:
        """Return a base64-encoded PNG."""


class AssetStore(Protocol):
    def put_png(self, key: str, b64: str) -> str:
        """Persist a PNG and return its URI."""

    def read_b64(self, uri: str) -> str:
        """Load a PNG previously stored under this URI as base64."""


class TaskSink(Protocol):
    def create_tasks(self, campaign_id: str, tasks: list[dict[str, Any]]) -> str:
        """Write tasks somewhere and return a location (URL or path)."""


def sniff_image(b64: str) -> tuple[str, str]:
    """Return (mime_type, file_extension) from the image's magic bytes."""
    head = base64.b64decode(b64[:64] + "=" * (-len(b64[:64]) % 4))
    if head.startswith(b"\x89PNG"):
        return "image/png", "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp", "webp"
    return "image/png", "png"


# --- Image generation via Vercel AI Gateway ----------------------------------


class OpenAICompatibleImageGenerator:
    """Image generation over an OpenAI-style HTTP API (OpenRouter, Vercel AI Gateway, etc.).

    POST {base_url}{path} with a Bearer key. OpenRouter's default is base
    https://openrouter.ai/api/v1 and path /images. Vercel's gateway uses
    /images/generations. Response is read from data[0].b64_json or data[0].url.
    """

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = GATEWAY_BASE_URL,
        path: str = "/images/generations",
        client: Any | None = None,
    ):
        import httpx

        self.model = model
        self.base_url = base_url.rstrip("/")
        self.path = path
        self.api_key = api_key
        self.client = client or httpx.Client(timeout=120)

    def generate(self, prompt: str) -> str:
        resp = post_with_retry(
            self.client,
            f"{self.base_url}{self.path}",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": self.model,
                "prompt": prompt[:IMAGE_PROMPT_LIMIT],
                "n": 1,
                "size": "1024x1024",
            },
        )
        if resp.status_code >= 300:
            raise RuntimeError(f"Image generation failed ({resp.status_code}): {resp.text}")
        item = resp.json()["data"][0]
        if item.get("b64_json"):
            return item["b64_json"]
        if item.get("url"):
            import httpx

            img = httpx.get(item["url"], timeout=60)
            img.raise_for_status()
            return base64.b64encode(img.content).decode("ascii")
        raise RuntimeError("Image response had neither b64_json nor url")


# --- AWS implementations -----------------------------------------------------


class S3AssetStore:
    def __init__(self, client: Any, bucket: str):
        self.client = client
        self.bucket = bucket

    def read_b64(self, uri: str) -> str:
        bucket, key = uri.removeprefix("s3://").split("/", 1)
        body = self.client.get_object(Bucket=bucket, Key=key)["Body"].read()
        return base64.b64encode(body).decode("ascii")

    def put_png(self, key: str, b64: str) -> str:
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=base64.b64decode(b64),
            ContentType="image/png",
        )
        return f"s3://{self.bucket}/{key}"


class NotionTaskSink:
    """Creates one Notion database page per task via the Notion REST API.

    The target database needs these properties (names are case-sensitive):
      Name (title), Owner (rich text), Campaign (rich text), Due (date).
    """

    API = "https://api.notion.com/v1/pages"
    NOTION_VERSION = "2022-06-28"

    def __init__(self, token: str, database_id: str, client: Any | None = None):
        import httpx

        self.database_id = database_id
        self.client = client or httpx.Client(
            timeout=30,
            headers={
                "Authorization": f"Bearer {token}",
                "Notion-Version": self.NOTION_VERSION,
                "Content-Type": "application/json",
            },
        )

    @staticmethod
    def _text(content: str) -> list[dict[str, Any]]:
        return [{"type": "text", "text": {"content": content[:2000]}}]

    def create_tasks(self, campaign_id: str, tasks: list[dict[str, Any]]) -> str:
        urls = []
        for task in tasks:
            properties: dict[str, Any] = {
                "Name": {"title": self._text(task["title"])},
                "Owner": {"rich_text": self._text(str(task.get("owner", "")))},
                "Campaign": {"rich_text": self._text(campaign_id)},
            }
            if task.get("due"):
                properties["Due"] = {"date": {"start": task["due"]}}
            resp = post_with_retry(
                self.client,
                self.API,
                json={"parent": {"database_id": self.database_id}, "properties": properties},
            )
            if resp.status_code >= 300:
                raise RuntimeError(f"Notion page creation failed ({resp.status_code}): {resp.text}")
            urls.append(resp.json().get("url", ""))
        return ", ".join(u for u in urls if u) or "notion:ok"


# --- Local fallbacks ---------------------------------------------------------


class LocalAssetStore:
    def __init__(self, root: str):
        self.root = Path(root)

    def read_b64(self, uri: str) -> str:
        return base64.b64encode(Path(uri).read_bytes()).decode("ascii")

    def put_png(self, key: str, b64: str) -> str:
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(b64))
        return str(path)


class LocalJsonTaskSink:
    """Appends each campaign's tasks to a JSON file. Stand-in for Notion MCP."""

    def __init__(self, path: str):
        self.path = Path(path)

    def create_tasks(self, campaign_id: str, tasks: list[dict[str, Any]]) -> str:
        records = json.loads(self.path.read_text()) if self.path.exists() else []
        records.append(
            {
                "campaign_id": campaign_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "tasks": tasks,
            }
        )
        self.path.write_text(json.dumps(records, indent=2))
        return str(self.path)
