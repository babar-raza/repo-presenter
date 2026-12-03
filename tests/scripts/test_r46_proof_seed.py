"""TC-030: the R46 frozen-code trust-proof's canonical-to-scratch pre-seeding.

Proves, with two SEPARATE local fixture repositories (never the same directory playing both
roles), that seeding reads canonical read-only and writes scratch write-only: canonical's own ref
state is checked byte-identical before and after the call, and scratch ends up holding exactly
what canonical held."""

from __future__ import annotations

from pathlib import Path

from scripts.r46_proof_seed import (
    ReplayedCell,
    SEED_REF_FAMILIES,
    cell_refs,
    seed_one_cell,
    seed_replayed_cells,
)

from repo_presenter.core.git_safety.git import run_git
from repo_presenter.core.state.bundle_store import BUNDLE_REF_PREFIX
from repo_presenter.core.state.git_backend import STATE_REF_PREFIX, _ref_key
from support import head_revision, init_git_repository


def _list_refs(repo: Path) -> dict[str, str]:
    result = run_git(["for-each-ref", "--format=%(refname) %(objectname)"], cwd=repo)
    assert result.returncode == 0, result.stderr
    refs: dict[str, str] = {}
    for line in result.stdout.strip().splitlines():
        if not line:
            continue
        name, sha = line.split(" ", 1)
        refs[name] = sha
    return refs


def _write_ref(repo: Path, ref: str, revision: str) -> None:
    result = run_git(["update-ref", ref, revision], cwd=repo)
    assert result.returncode == 0, result.stderr


def _seeded_cell(canonical: Path) -> tuple[ReplayedCell, str]:
    """A REPLAYED cell whose state-record and bundle refs already exist on ``canonical``,
    pointing at its own current commit (standing in for a real sealed state/bundle)."""
    revision = head_revision(canonical)
    cell = ReplayedCell(repository="org/widget", lane="R", revision=revision)
    for ref in cell_refs(cell):
        _write_ref(canonical, ref, revision)
    return cell, revision


class TestCellRefs:
    def test_names_the_state_and_bundle_refs_for_the_cell(self) -> None:
        cell = ReplayedCell(repository="org/widget", lane="R", revision="a" * 40)
        key = _ref_key("org/widget", "R")

        refs = cell_refs(cell)

        assert refs == (f"{STATE_REF_PREFIX}/{key}", f"{BUNDLE_REF_PREFIX}/{key}")
        assert SEED_REF_FAMILIES == (STATE_REF_PREFIX, BUNDLE_REF_PREFIX)


class TestSeedOneCell:
    def test_copies_the_refs_from_canonical_to_scratch(self, tmp_path: Path) -> None:
        canonical = init_git_repository(tmp_path / "canonical")
        scratch = init_git_repository(tmp_path / "scratch")
        cell, revision = _seeded_cell(canonical)

        result = seed_one_cell(
            cell, canonical=str(canonical), scratch=str(scratch), workdir=tmp_path / "work"
        )

        assert set(result.refs_copied) == set(cell_refs(cell))
        assert result.refs_missing_on_canonical == ()
        scratch_refs = _list_refs(scratch)
        for ref in cell_refs(cell):
            assert scratch_refs[ref] == revision

    def test_never_writes_to_the_remote_it_reads_from(self, tmp_path: Path) -> None:
        """Canonical and scratch are two SEPARATE fixture repositories -- never the same
        directory playing both roles. Canonical's own ref state (every ref, not just the
        cell's) is byte-identical before and after the call."""
        canonical = init_git_repository(tmp_path / "canonical")
        scratch = init_git_repository(tmp_path / "scratch")
        assert canonical != scratch
        cell, _revision = _seeded_cell(canonical)
        before = _list_refs(canonical)

        seed_one_cell(
            cell, canonical=str(canonical), scratch=str(scratch), workdir=tmp_path / "work"
        )

        after = _list_refs(canonical)
        assert after == before

    def test_a_cell_with_no_prior_canonical_state_is_recorded_missing_not_an_error(
        self, tmp_path: Path
    ) -> None:
        canonical = init_git_repository(tmp_path / "canonical")
        scratch = init_git_repository(tmp_path / "scratch")
        scratch_refs_before = _list_refs(scratch)
        cell = ReplayedCell(repository="org/never-sealed", lane="R", revision="a" * 40)

        result = seed_one_cell(
            cell, canonical=str(canonical), scratch=str(scratch), workdir=tmp_path / "work"
        )

        assert result.refs_copied == ()
        assert set(result.refs_missing_on_canonical) == set(cell_refs(cell))
        # nothing was written to scratch for a cell canonical never held
        assert _list_refs(scratch) == scratch_refs_before


class TestSeedReplayedCells:
    def test_seeds_every_cell_once(self, tmp_path: Path) -> None:
        canonical = init_git_repository(tmp_path / "canonical")
        scratch = init_git_repository(tmp_path / "scratch")
        revision = head_revision(canonical)
        cells = [
            ReplayedCell(repository="org/one", lane="R", revision=revision),
            ReplayedCell(repository="org/two", lane="R", revision=revision),
        ]
        for cell in cells:
            for ref in cell_refs(cell):
                _write_ref(canonical, ref, revision)

        results = seed_replayed_cells(
            cells, canonical=str(canonical), scratch=str(scratch), workdir=tmp_path / "work"
        )

        assert len(results) == 2
        scratch_refs = _list_refs(scratch)
        for cell in cells:
            for ref in cell_refs(cell):
                assert scratch_refs[ref] == revision
