"""T-18 back end: regenerate menu takes (voice, script) reuse the parent's brain artifacts from its private job bundle."""
import json
import pathlib
import shutil

import pytest
import yaml

from pipeline import previews
from scripts import director_make as dm, director_publish
from test_brains_p3 import _built, made  # noqa: F401

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_take_inputs_are_validated():
    i = dm.read_inputs({"MODE": "new_take", "PARENT_JOB": "p3job", "TAKE": "voice"})
    assert i["take"] == "voice"
    assert dm.read_inputs({"MODE": "new_take", "PARENT_JOB": "p3job"})["take"] == "script"
    assert dm.read_inputs({})["take"] is None
    with pytest.raises(dm.Refused):
        dm.read_inputs({"MODE": "new_take", "PARENT_JOB": "p3job", "TAKE": "music"})


def test_bundle_carries_brain_artifacts(made):  # noqa: F811
    names = {p.name for p in director_publish.bundle_files(made)}
    assert {"brains__strategist.json", "brains__writer.json", "brains__planner.json"} <= names


def _bundle_fetcher(made):  # noqa: F811
    files = director_publish.bundle_files(made)

    def fetch(tag, dest):
        assert tag == f"job-{made}"
        for f in files:
            shutil.copyfile(f, pathlib.Path(dest) / f.name)
    return fetch


@pytest.mark.parametrize("take,kept", [("voice", ("strategist", "writer", "planner")), ("script", ("strategist",))])
def test_seed_take_copies_only_what_the_take_keeps(made, take, kept):  # noqa: F811
    inputs = dm.read_inputs({"JOB_ID": f"t{take}", "MODE": "new_take", "PARENT_JOB": made, "TAKE": take})
    assert dm.seed_take(inputs, _bundle_fetcher(made)) == kept
    brains = previews.job_dir(f"t{take}") / "brains"
    assert sorted(p.stem for p in brains.glob("*.json")) == sorted(kept)
    parent = json.loads((previews.job_dir(made) / "brains" / "strategist.json").read_text())
    assert json.loads((brains / "strategist.json").read_text()) == parent


def test_take_without_parent_artifacts_needs_attention(tmp_path):
    def empty(tag, dest):
        pass
    r = dm.make({"JOB_ID": "orphan", "MODE": "new_take", "PARENT_JOB": "old1", "TAKE": "voice"},
                maker=lambda i, **k: pytest.fail("maker must not run"), fetch_bundle=empty)
    assert r["status"] == "needs_attention" and "no saved" in r["reason"]


def test_script_take_uses_another_hook(made, monkeypatch):  # noqa: F811
    """The orchestrator gives the Writer the parent's brief with its hooks rotated, so the script opens differently."""
    from pipeline.brains import orchestrator, writer
    seen = {}
    real = writer.build

    def spy(ctx, inputs, router=None):
        seen["hook0"] = inputs["brief"]["hooks"][0]
        raise RuntimeError("stop after the writer")
    monkeypatch.setattr(writer, "build", spy)
    inputs = dm.read_inputs({"JOB_ID": "tscript2", "MODE": "new_take", "PARENT_JOB": made, "TAKE": "script"})
    dm.seed_take(inputs, _bundle_fetcher(made))
    brief = json.loads((previews.job_dir(made) / "brains" / "strategist.json").read_text())
    with pytest.raises(RuntimeError):
        orchestrator.make_job(inputs)
    assert real and (len(brief["hooks"]) < 2 or seen["hook0"] == brief["hooks"][1])


def test_make_workflow_has_take_input_passed_by_env():
    wf = yaml.safe_load((ROOT / ".github/workflows/director-make.yml").read_text(encoding="utf-8"))
    inputs = wf[True]["workflow_dispatch"]["inputs"]
    assert inputs["take"]["options"] == ["script", "voice"]
    env = wf["jobs"]["make"]["env"]
    assert env["TAKE"] == "${{ inputs.take }}" and env["GH_TOKEN"] == "${{ github.token }}"
