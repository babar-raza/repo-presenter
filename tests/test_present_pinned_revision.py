"""TC-030: ``pinned_revision`` threaded through present.py's two real facts/generation call
sites -- ``facts_pipeline`` (the hosted execution path) and ``combined_pipeline`` (local/offline).

A local fixture repository with two distinguishable commits proves each pipeline actually lands
on the pinned (older) revision when given one, and keeps reading the live head when it is not --
the R46 frozen-code trust proof's REPLAYED-mode cells (plan sec 6). ``cascade_pipeline`` already
re-clones at exactly the revision its facts manifest recorded (``clone_pinned`` with
``manifest.source_revision``) and is out of this card's scope; ``parity_gate.py``'s
``fetch_benchmark`` call site is explicitly left untouched."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from support import commit_all, head_revision, init_git_repository, monitor_registry_entry, write_registry_file

from repo_presenter import present
from repo_presenter.present import combined_pipeline, facts_pipeline
from repo_presenter.readme.evidence.facts import links

REPO = "aspose-widget-foss/Aspose.Widget-FOSS-for-Python"


@pytest.fixture(autouse=True)
def _no_link_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def fetch(url: str, transport: object = None) -> tuple[int, str]:
        return 200, url

    monkeypatch.setattr(links, "fetch_status", fetch)


def _two_commit_upstream(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    """A disposable upstream with two commits, cloned through ``file://`` instead of GitHub.
    Returns (old_revision, new_revision)."""
    root = init_git_repository(tmp_path / "upstream")
    (root / "LICENSE").write_text(
        "MIT License\n\nPermission is hereby granted.\n", encoding="utf-8"
    )
    (root / "widget.py").write_text("def render():\n    return 1\n", encoding="utf-8")
    old_revision = commit_all(root, "first")
    (root / "widget.py").write_text("def render():\n    return 2\n", encoding="utf-8")
    new_revision = commit_all(root, "second")
    monkeypatch.setattr(present, "_clone_url", lambda repository: root.as_uri())
    return old_revision, new_revision


@pytest.fixture
def registry(tmp_path: Path) -> Path:
    return write_registry_file(
        tmp_path / "reg", [monitor_registry_entry(REPO, mode="full", repository_id=42)]
    )


class TestFactsPipelinePinnedRevision:
    def test_pins_an_exact_historical_revision_not_the_live_head(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, registry: Path
    ) -> None:
        old_revision, new_revision = _two_commit_upstream(tmp_path, monkeypatch)

        manifest = facts_pipeline(
            repository=REPO,
            ecosystem="python",
            workdir=tmp_path / "work",
            facts_dir=tmp_path / "handoff",
            registry_path=registry,
            pinned_revision=old_revision,
        )

        assert manifest.source_revision == old_revision
        assert manifest.source_revision != new_revision
        assert head_revision(tmp_path / "work" / "clone") == old_revision

    def test_without_pinned_revision_still_reads_the_live_head(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, registry: Path
    ) -> None:
        _old_revision, new_revision = _two_commit_upstream(tmp_path, monkeypatch)

        manifest = facts_pipeline(
            repository=REPO,
            ecosystem="python",
            workdir=tmp_path / "work",
            facts_dir=tmp_path / "handoff",
            registry_path=registry,
        )

        assert manifest.source_revision == new_revision


class TestCombinedPipelinePinnedRevision:
    def test_pins_an_exact_historical_revision_not_the_live_head(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, registry: Path
    ) -> None:
        old_revision, _new_revision = _two_commit_upstream(tmp_path, monkeypatch)
        seen: dict[str, Any] = {}

        def fake_lane_and_seal(lane: str, **kwargs: Any) -> None:
            seen["lane"] = lane
            seen["clone_path"] = kwargs["clone_path"]

        monkeypatch.setattr(present, "_lane_and_seal", fake_lane_and_seal)

        combined_pipeline(
            repository=REPO,
            ecosystem="python",
            workdir=tmp_path / "work",
            candidates_root=tmp_path / "candidates",
            config=object(),  # type: ignore[arg-type]
            read_token=None,
            prompts_path=Path("unused-prompts.yaml"),
            registry_path=registry,
            pinned_revision=old_revision,
        )

        assert head_revision(seen["clone_path"]) == old_revision

    def test_without_pinned_revision_still_reads_the_live_head(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, registry: Path
    ) -> None:
        _old_revision, new_revision = _two_commit_upstream(tmp_path, monkeypatch)
        seen: dict[str, Any] = {}

        def fake_lane_and_seal(lane: str, **kwargs: Any) -> None:
            seen["clone_path"] = kwargs["clone_path"]

        monkeypatch.setattr(present, "_lane_and_seal", fake_lane_and_seal)

        combined_pipeline(
            repository=REPO,
            ecosystem="python",
            workdir=tmp_path / "work",
            candidates_root=tmp_path / "candidates",
            config=object(),  # type: ignore[arg-type]
            read_token=None,
            prompts_path=Path("unused-prompts.yaml"),
            registry_path=registry,
        )

        assert head_revision(seen["clone_path"]) == new_revision
