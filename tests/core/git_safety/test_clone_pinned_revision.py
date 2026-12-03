"""TC-030: ``pinned_read_only_clone``'s new ``pinned_revision`` parameter (R46 frozen-code trust
proof's REPLAYED-mode cells, plan sec 6).

No network: a local fixture repository with two distinguishable commits stands in for the
remote, exactly as ``test_clone.py`` does for the existing always-latest behavior."""

from __future__ import annotations

from pathlib import Path

import pytest

from repo_presenter.core.errors import GitSafetyError
from repo_presenter.core.git_safety.clone import (
    clone_at_revision,
    pinned_read_only_clone,
)
from repo_presenter.core.git_safety.git import run_git
from repo_presenter.core.git_safety.hooks import BLOCK_MARKER
from repo_presenter.core.git_safety.neuter import DISABLED_PUSH_URL
from support import commit_all, head_revision, init_git_repository


def _two_commit_repo(root: Path) -> tuple[Path, str, str]:
    source = init_git_repository(root)
    old_revision = head_revision(source)
    (source / "CHANGED.txt").write_text("second commit\n", encoding="utf-8")
    new_revision = commit_all(source, "second")
    assert new_revision != old_revision
    return source, old_revision, new_revision


class TestPinnedRevisionParameter:
    def test_pinned_revision_checks_out_the_older_commit_not_the_live_head(
        self, tmp_path: Path
    ) -> None:
        source, old_revision, new_revision = _two_commit_repo(tmp_path / "source")
        destination = tmp_path / "clone"

        clone = pinned_read_only_clone(
            str(source), destination, pinned_revision=old_revision
        )

        assert clone.revision == old_revision
        assert clone.revision != new_revision
        assert head_revision(destination) == old_revision
        assert not (destination / "CHANGED.txt").exists()

    def test_omitting_pinned_revision_still_reads_the_live_head(self, tmp_path: Path) -> None:
        source, old_revision, new_revision = _two_commit_repo(tmp_path / "source")
        destination = tmp_path / "clone"

        clone = pinned_read_only_clone(str(source), destination)

        assert clone.revision == new_revision
        assert head_revision(destination) == new_revision

    def test_none_is_the_explicit_default_and_behaves_identically(self, tmp_path: Path) -> None:
        source, _old_revision, new_revision = _two_commit_repo(tmp_path / "source")
        destination = tmp_path / "clone"

        clone = pinned_read_only_clone(str(source), destination, pinned_revision=None)

        assert clone.revision == new_revision

    def test_the_pinned_clone_is_still_neutered_hooked_and_verified(self, tmp_path: Path) -> None:
        source, old_revision, _new_revision = _two_commit_repo(tmp_path / "source")
        destination = tmp_path / "clone"

        clone = pinned_read_only_clone(
            str(source), destination, pinned_revision=old_revision
        )

        assert clone.proof.ok
        assert clone.proof.push_url == DISABLED_PUSH_URL
        push = run_git(["push", "origin", "HEAD:refs/heads/main"], cwd=destination)
        assert push.returncode != 0
        assert BLOCK_MARKER in push.stderr or "DISABLED" in push.stderr

    def test_an_unknown_pinned_revision_fails_closed(self, tmp_path: Path) -> None:
        source, _old_revision, _new_revision = _two_commit_repo(tmp_path / "source")
        destination = tmp_path / "clone"
        bogus = "0" * 40

        with pytest.raises(GitSafetyError):
            pinned_read_only_clone(str(source), destination, pinned_revision=bogus)
        assert not destination.exists()


class TestCloneAtRevision:
    def test_clones_and_checks_out_exactly_the_given_revision(self, tmp_path: Path) -> None:
        source, old_revision, new_revision = _two_commit_repo(tmp_path / "source")
        destination = tmp_path / "clone"

        clone = clone_at_revision(str(source), old_revision, destination)

        assert clone.revision == old_revision
        assert head_revision(destination) == old_revision
        assert clone.path == destination

    def test_every_clone_is_fresh(self, tmp_path: Path) -> None:
        source, old_revision, _new_revision = _two_commit_repo(tmp_path / "source")
        destination = tmp_path / "clone"
        clone_at_revision(str(source), old_revision, destination)
        (destination / "stray.txt").write_text("must not survive\n", encoding="utf-8")

        clone_at_revision(str(source), old_revision, destination)

        assert not (destination / "stray.txt").exists()

    def test_a_nonexistent_revision_fails_closed_with_no_destination_left_behind(
        self, tmp_path: Path
    ) -> None:
        source, _old_revision, _new_revision = _two_commit_repo(tmp_path / "source")
        destination = tmp_path / "clone"

        with pytest.raises(GitSafetyError):
            clone_at_revision(str(source), "f" * 40, destination)
        assert not destination.exists()
