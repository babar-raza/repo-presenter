"""TC-030: one-time canonical-to-scratch pre-seeding for the R46 frozen-code trust proof's
REPLAYED-mode cells (plan sec 6).

Given the fixed set of REPLAYED-mode ``(repository, lane, revision)`` tuples
``r46_proof_manifest.py`` recorded, and two remotes (``canonical``, the project's own real state
remote; ``scratch``, the proof's own disposable remote), this reads each cell's current
state-record and bundle ref from ``canonical`` -- READ-ONLY, through ``fetch`` alone -- and writes
it into ``scratch`` at the identically-named ref -- WRITE-ONLY, through ``push`` alone. The two
verbs are never issued against the same remote by construction: nothing here ever pushes to
``canonical`` or fetches from ``scratch``. Called once, before pass 1 of the proof; never from
inside pass 1 or pass 2 themselves, which read ``scratch`` the exact way the real system reads
``origin``.

This is the one script in the whole R46 proof machinery allowed to write ANY ref at all; every
other proof script (``r46_proof_manifest.py``, ``r46_proof_score.py``,
``r46_proof_check_freeze.py``) only reads.

    python scripts/r46_proof_seed.py --canonical <url> --scratch <url> --workdir .r46-seed \
        --cell repo/one R rev123 --cell repo/two R rev456
"""

from __future__ import annotations

import argparse
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from repo_presenter.core.errors import GitSafetyError
from repo_presenter.core.git_safety.git import run_git
from repo_presenter.core.state.bundle_store import BUNDLE_REF_PREFIX
from repo_presenter.core.state.git_backend import STATE_REF_PREFIX, _ref_key

#: The two ref families a cell's current state lives under (``core/state/git_backend.py``,
#: ``core/state/bundle_store.py``) -- the "current bundle/record" the card names.
SEED_REF_FAMILIES: tuple[str, str] = (STATE_REF_PREFIX, BUNDLE_REF_PREFIX)


@dataclass(frozen=True)
class ReplayedCell:
    """One REPLAYED-mode cell the manifest recorded. ``revision`` is carried for audit only --
    pre-seeding copies whatever the canonical ref currently holds, never re-derives it from
    ``revision`` itself."""

    repository: str
    lane: str
    revision: str


@dataclass(frozen=True)
class SeedResult:
    cell: ReplayedCell
    refs_copied: tuple[str, ...]
    refs_missing_on_canonical: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "repository": self.cell.repository,
            "lane": self.cell.lane,
            "revision": self.cell.revision,
            "refs_copied": list(self.refs_copied),
            "refs_missing_on_canonical": list(self.refs_missing_on_canonical),
        }


def cell_refs(cell: ReplayedCell) -> tuple[str, ...]:
    """The ref names this cell's pre-seeding copies: its state record and its bundle."""
    key = _ref_key(cell.repository, cell.lane)
    return tuple(f"{prefix}/{key}" for prefix in SEED_REF_FAMILIES)


def ensure_plumbing_workspace(workdir: Path) -> Path:
    """A disposable local bare repository to stage the fetch/push through -- never the control
    checkout, so a seeding run cannot collide with anything else using ``cwd``."""
    git_dir = workdir / "plumbing.git"
    if not (git_dir / "HEAD").exists():
        git_dir.mkdir(parents=True, exist_ok=True)
        result = run_git(["init", "--bare", "-q", str(git_dir)])
        if result.returncode != 0:
            raise GitSafetyError(f"initializing the seed workspace at {git_dir} failed: {result.stderr}")
    return git_dir


def _read_only_fetch(
    git_dir: Path, canonical: str, ref: str, *, into: str, timeout: float = 120
) -> bool:
    """Fetch ``ref`` from ``canonical`` into the local ref ``into``. The only verb issued against
    ``canonical`` is ``fetch`` -- never a push, never any write. Returns whether the ref existed
    on canonical (``False`` is not an error: a REPLAYED cell with no prior state yet).

    Deliberately NOT ``--depth=1`` (unlike ``core/state/git_backend.py``'s own read-only fetch,
    which only ever reads the checked-out tree afterwards): this ref is about to be pushed on to
    ``scratch``, and a remote refuses to receive a push built from a shallow, grafted history
    ("shallow update not allowed") -- a full fetch of just this one ref still transfers only the
    objects that ref actually needs, it just does not mark them shallow.
    """
    result = run_git(
        ["fetch", "--no-write-fetch-head", "--no-tags", canonical, f"+{ref}:{into}"],
        cwd=git_dir,
        timeout=timeout,
    )
    if result.returncode == 0:
        return True
    if "couldn't find remote ref" in result.stderr.lower():
        return False
    raise GitSafetyError(f"reading {ref} from canonical ({canonical}) failed: {result.stderr}")


def _write_only_push(
    git_dir: Path, scratch: str, local_ref: str, *, as_ref: str, timeout: float = 120
) -> None:
    """Push the local ref just read from canonical to ``scratch`` at the identical name. The only
    verb issued against ``scratch`` is ``push`` -- never a fetch, never a read."""
    result = run_git(
        ["push", "--force", scratch, f"{local_ref}:{as_ref}"], cwd=git_dir, timeout=timeout
    )
    if result.returncode != 0:
        raise GitSafetyError(f"writing {as_ref} to scratch ({scratch}) failed: {result.stderr}")


def seed_one_cell(
    cell: ReplayedCell, *, canonical: str, scratch: str, workdir: Path
) -> SeedResult:
    """Copy this cell's state-record and bundle refs, once: ``fetch`` from ``canonical``
    (read-only), then ``push`` to ``scratch`` (write-only) -- the two remotes are never both
    targets of the same git verb, so this function cannot write to the remote it reads from."""
    git_dir = ensure_plumbing_workspace(workdir)
    key = _ref_key(cell.repository, cell.lane)
    copied: list[str] = []
    missing: list[str] = []
    for ref in cell_refs(cell):
        local_ref = f"refs/r46-proof-seed/{key}/{ref.rsplit('/', 1)[-1]}"
        existed = _read_only_fetch(git_dir, canonical, ref, into=local_ref)
        if not existed:
            missing.append(ref)
            continue
        _write_only_push(git_dir, scratch, local_ref, as_ref=ref)
        copied.append(ref)
    return SeedResult(cell=cell, refs_copied=tuple(copied), refs_missing_on_canonical=tuple(missing))


def seed_replayed_cells(
    cells: Iterable[ReplayedCell], *, canonical: str, scratch: str, workdir: Path
) -> list[SeedResult]:
    """Seed every REPLAYED-mode cell, once. Call this before pass 1 -- never from inside pass 1 or
    pass 2 themselves."""
    return [
        seed_one_cell(cell, canonical=canonical, scratch=scratch, workdir=workdir)
        for cell in cells
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pre-seed scratch with every REPLAYED-mode cell's current canonical state."
    )
    parser.add_argument("--canonical", required=True)
    parser.add_argument("--scratch", required=True)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument(
        "--cell",
        dest="cells",
        action="append",
        nargs=3,
        metavar=("REPOSITORY", "LANE", "REVISION"),
        default=[],
    )
    args = parser.parse_args(argv)

    cells = [ReplayedCell(repository=r, lane=l, revision=rev) for r, l, rev in args.cells]
    results = seed_replayed_cells(
        cells, canonical=args.canonical, scratch=args.scratch, workdir=args.workdir
    )
    for result in results:
        print(
            f"seeded {result.cell.repository}:{result.cell.lane} - "
            f"copied {len(result.refs_copied)}, missing {len(result.refs_missing_on_canonical)}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
