"""Offline tests for the Creative Director graph. No AWS calls: all clients are fakes."""

from __future__ import annotations

from studio.agents import Deps
from studio.config import Settings
from studio.graph import build_graph
from studio.schemas import STYLES, CopySet, CopyVariant, Critique, StyleScore, Strategy, Task, Timeline

# 1x1 PNG, base64
FAKE_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="


class FakeBound:
    def __init__(self, llm: "FakeLLM", schema: type):
        self.llm, self.schema = llm, schema

    def invoke(self, messages, config=None):
        self.llm.calls.append(self.schema.__name__)
        queue = self.llm.responses[self.schema]
        return queue.pop(0) if len(queue) > 1 else queue[0]


class FakeLLM:
    def __init__(self, responses: dict[type, list]):
        self.responses = responses
        self.calls: list[str] = []

    def with_structured_output(self, schema, **kwargs):
        return FakeBound(self, schema)


class FakeImages:
    def __init__(self):
        self.prompts: list[str] = []

    def generate(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return FAKE_PNG


class FakeAssets:
    def __init__(self):
        self.keys: list[str] = []

    def put_png(self, key: str, b64: str) -> str:
        self.keys.append(key)
        return f"s3://test/{key}"

    def read_b64(self, uri: str) -> str:
        return FAKE_PNG


class FakeTasks:
    def __init__(self):
        self.calls: list[tuple[str, list]] = []

    def create_tasks(self, campaign_id, tasks):
        self.calls.append((campaign_id, tasks))
        return "tasks://ok"


def _copy_set() -> CopySet:
    return CopySet(
        variants=[
            CopyVariant(style=s, caption=f"{s} caption", hashtags=["#a"], image_prompt=f"{s} image")
            for s in STYLES
        ]
    )


def _scores(d: dict[str, int]) -> list[StyleScore]:
    return [StyleScore(style=k, score=v) for k, v in d.items()]


def _critique(score: int, copy_feedback: str = "", design_feedback: str = "") -> Critique:
    return Critique(
        copy_scores=_scores({s: score for s in STYLES}),
        image_scores=_scores({s: score for s in STYLES}),
        copy_feedback=copy_feedback,
        design_feedback=design_feedback,
    )


def _run(critiques: list[Critique], max_revisions: int = 3):
    llm = FakeLLM(
        {
            Strategy: [Strategy(audience="a", competitors=["x"], trends=["t"], positioning="p")],
            CopySet: [_copy_set()],
            Critique: critiques,
            Timeline: [Timeline(tasks=[Task(title="Launch", owner="pm", days_from_start=0)])],
        }
    )
    images, assets, tasks = FakeImages(), FakeAssets(), FakeTasks()
    settings = Settings(
        region="us-east-1",
        llm_model_id="x",
        image_model_id="y",
        s3_bucket=None,
        pass_score=7,
        max_revisions=max_revisions,
        tasks_path="unused.json",
        output_dir="unused",
    )
    deps = Deps(llm=llm, images=images, assets=assets, tasks=tasks, settings=settings)
    final = build_graph(deps).invoke({"brief": {"campaign_id": "cmp-test"}, "revisions": 0})
    return final, llm, images, tasks


def test_approves_first_pass_and_runs_pm():
    final, llm, _, tasks = _run([_critique(8)])
    assert final["status"] == "approved"
    assert final["verdict"] == "APPROVED"
    assert final["revisions"] == 0
    assert llm.calls.count("CopySet") == 1
    assert tasks.calls == []  # tasks wait for approval
    assert final["timeline"]


def test_copy_feedback_reroutes_to_copywriter_then_approves():
    final, llm, _, tasks = _run([_critique(5, copy_feedback="more energy"), _critique(8)])
    assert final["status"] == "approved"
    assert final["revisions"] == 1
    assert llm.calls.count("CopySet") == 2  # copywriter re-ran
    assert tasks.calls == []


def test_design_only_feedback_skips_copywriter():
    final, llm, images, _ = _run(
        [_critique(5, design_feedback="brighter palette"), _critique(8)]
    )
    assert final["status"] == "approved"
    assert llm.calls.count("CopySet") == 1  # copywriter not re-run
    assert any("brighter palette" in p for p in images.prompts)  # designer got the note


def test_revision_cap_stops_loop_and_skips_pm():
    final, _, _, tasks = _run(
        [_critique(4, copy_feedback="still bad")] * 5, max_revisions=2
    )
    assert final["status"] == "unapproved"
    assert final["verdict"] == "NEEDS_REVISION"
    assert final["revisions"] == 2
    assert tasks.calls == []  # PM never ran


def test_gate_fails_when_one_score_is_below_threshold():
    crit = Critique(
        copy_scores=_scores({s: 9 for s in STYLES}),
        image_scores=_scores({"inspirational": 9, "educational": 6, "community": 9}),
        copy_feedback="",
        design_feedback="fix educational image",
    )
    final, _, _, _ = _run([crit, _critique(8)])
    assert final["revisions"] == 1  # the 6 forced a revision despite high averages


def test_state_never_holds_image_bytes():
    final, _, _, _ = _run([_critique(8)])
    for img in final["images"].values():
        assert set(img) == {"uri"}  # path only; the critic loads bytes from storage
