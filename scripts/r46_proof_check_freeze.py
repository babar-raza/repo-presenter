"""TC-030: pass 2's own first step of the R46 frozen-code trust proof (plan sec 6.1 point 2).

A source-tree SHA pin alone cannot freeze which workflow DEFINITION GitHub Actions resolves to
run a job for that SHA -- only the two tracked workflow files' own bytes, hashed at pass-1
dispatch time and recorded on the manifest (``r46_proof_manifest.py``), do. Before any other step
of pass 2 runs, this checks out ``main`` fresh, re-hashes the same two workflow files, and
compares against the manifest's recorded ``workflow_file_hashes``. Any mismatch exits
INVALIDATED; nothing else in pass 2 is trustworthy once the workflow definition itself may have
moved.

    python scripts/r46_proof_check_freeze.py --manifest r46_proof_manifest.json --repo-root .

This module builds and zero-call-tests the FREEZE-CHECK MACHINERY only; it never writes any
``.github/**`` file and never touches ``data/r46_proof_destination.json`` (TC-030a, a separate,
later card).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.r46_proof_manifest import (
    DEFAULT_WORKFLOW_FILES,
    hash_workflow_files,
    load_manifest,
)

from repo_presenter.core.git_safety.git import run_git

#: Distinct from an ordinary error exit (1): a mismatch here means pass 2's own premise --
#: running the SAME workflow definition pass 1 recorded -- is false, not merely that some step
#: failed.
INVALIDATED_EXIT_CODE = 3


class FreezeCheckoutError(RuntimeError):
    """The local ``main`` checkout itself could not be refreshed before hashing."""


@dataclass(frozen=True)
class FreezeCheckResult:
    ok: bool
    mismatches: tuple[str, ...]
    current_hashes: dict[str, str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "mismatches": list(self.mismatches),
            "current_hashes": self.current_hashes,
        }


def verify_freeze(manifest: dict[str, Any], current_hashes: dict[str, str]) -> FreezeCheckResult:
    """Pure comparison: every workflow file the manifest recorded must hash identically now.

    A workflow file the manifest did not record (an unrelated file added since) is never
    compared -- freeze is only ever claimed over the two tracked files, recorded by name."""
    recorded: dict[str, str] = manifest.get("workflow_file_hashes", {})
    mismatches = tuple(
        sorted(
            path
            for path, recorded_hash in recorded.items()
            if current_hashes.get(path) != recorded_hash
        )
    )
    return FreezeCheckResult(ok=not mismatches, mismatches=mismatches, current_hashes=current_hashes)


def checkout_main_fresh(repo_root: Path, *, remote: str = "origin", timeout: float = 120) -> None:
    """Fetch and hard-reset to ``<remote>/main`` -- a fresh checkout, never relying on whatever
    pass 1 (or anything else) happened to leave on disk."""
    fetch = run_git(["fetch", remote, "main"], cwd=repo_root, timeout=timeout)
    if fetch.returncode != 0:
        raise FreezeCheckoutError(f"fetching {remote}/main failed: {fetch.stderr}")
    checkout = run_git(["checkout", "main"], cwd=repo_root, timeout=timeout)
    if checkout.returncode != 0:
        raise FreezeCheckoutError(f"checking out main failed: {checkout.stderr}")
    reset = run_git(["reset", "--hard", f"{remote}/main"], cwd=repo_root, timeout=timeout)
    if reset.returncode != 0:
        raise FreezeCheckoutError(f"resetting to {remote}/main failed: {reset.stderr}")


def check_freeze(
    manifest_path: Path,
    repo_root: Path,
    *,
    workflow_files: Sequence[Path] = DEFAULT_WORKFLOW_FILES,
    skip_checkout: bool = False,
    remote: str = "origin",
) -> FreezeCheckResult:
    """Pass 2's own first step: refresh ``main`` (unless ``skip_checkout``, for a caller that has
    already done so or that supplies a fixture tree directly), re-hash, and compare."""
    if not skip_checkout:
        checkout_main_fresh(repo_root, remote=remote)
    manifest = load_manifest(manifest_path)
    current_hashes = hash_workflow_files(repo_root, workflow_files)
    return verify_freeze(manifest, current_hashes)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pass 2's first step: fail INVALIDATED if the tracked workflow files moved."
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--remote", default="origin")
    parser.add_argument(
        "--skip-checkout",
        action="store_true",
        help="hash the tree as it stands instead of refreshing main first (a caller that already "
        "checked out main, or a test fixture tree)",
    )
    args = parser.parse_args(argv)

    try:
        result = check_freeze(
            args.manifest,
            args.repo_root,
            skip_checkout=args.skip_checkout,
            remote=args.remote,
        )
    except FreezeCheckoutError as exc:
        print(f"INVALIDATED: cannot refresh main before the freeze check: {exc}", file=sys.stderr)
        return INVALIDATED_EXIT_CODE

    if result.ok:
        print("freeze check: OK, the tracked workflow files are unchanged since pass 1")
        return 0
    print(
        f"INVALIDATED: workflow file hash mismatch since pass 1: {', '.join(result.mismatches)}",
        file=sys.stderr,
    )
    return INVALIDATED_EXIT_CODE


if __name__ == "__main__":
    raise SystemExit(main())
