"""Shared test setup: every test uses temporary queue / data / log files.

Real project files (queue/queue.json, data/*, logs/*, data/used_topics.json) are NEVER touched by tests.
"""
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import budget, config, queue, topic_rules  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_yasgu_data(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(queue, "FILE", tmp_path / "queue.json")
    monkeypatch.setattr(queue, "VIEWS_FILE", tmp_path / "views.json")
    monkeypatch.setattr(budget, "FILE", tmp_path / "budget.json")
    monkeypatch.setattr(budget, "KILL_FILE", tmp_path / "kill_switch.json")
    monkeypatch.setattr(config, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(topic_rules, "USED", tmp_path / "used_topics.json")
    from pipeline.brains import memory
    monkeypatch.setattr(memory, "FILE", tmp_path / "memory" / "videos.json")
    return tmp_path
