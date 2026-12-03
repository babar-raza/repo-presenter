"""TC-030: the R46 frozen-code trust-proof's fixed cohort/mode manifest (plan sec 6).

Builds, once, a manifest that pass 1 and pass 2 of the isolated R46 proof read identically:
for every active (repository, lane) cell, a fixed mode (``FRESH`` or ``REPLAYED``), the pinned
upstream revision REPLAYED cells must read, and the two tracked workflow files' own hashes at
pass-1 dispatch time -- a source-tree SHA pin alone cannot freeze which workflow DEFINITION
GitHub Actions resolves to run a job (plan sec 6.1 point 2), only the two tracked workflow
files' own bytes do; ``r46_proof_check_freeze.py`` is pass 2's own first step, comparing against
exactly these recorded hashes.

FRESH-mode selection is evidence-based, with no numeric cap on the mandatory rules:

    1. every not-yet-ACCEPTED cell (mandatory)
    2. every cell with a previously observed named failure class already in the backlog
    3. at least one cell per distinct platform in ``data/registry.json``
    4. a small, fixed number of difficulty-free cells as positive controls

Every other cell is REPLAYED. This module builds and zero-call-tests the MANIFEST MACHINERY
only -- it does not dispatch the real 39-cell hosted pass (TC-030a, a separate card by
construction: ``ops/gatectl.py``'s ``GLOBAL_DENY`` keeps any ``.github/**`` write and
``data/r46_proof_destination.json`` out of this card's own ``write_paths``).

    python scripts/r46_proof_manifest.py --registry data/registry.json --code-sha <sha> \
        --accepted repo/one repo/two --out r46_proof_manifest.json
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY_PATH = REPO_ROOT / "data" / "registry.json"

#: The two workflow files whose DEFINITION (not just the source tree's SHA) must stay unchanged
#: between pass 1 and pass 2, or GitHub Actions could resolve a different job for the same SHA.
DEFAULT_WORKFLOW_FILES: tuple[Path, ...] = (
    Path(".github/workflows/present.yml"),
    Path(".github/workflows/recertify.yml"),
)

MODE_FRESH = "FRESH"
MODE_REPLAYED = "REPLAYED"
LANE_R = "R"

#: Positive controls are capped small and fixed, never grown to pad the FRESH subset -- the rule
#: names "a small number", not a target count; the mandatory/backlog/platform rules above carry
#: no cap at all.
DEFAULT_CONTROL_COUNT = 2


@dataclasses.dataclass(frozen=True)
class CellInput:
    """One (repository, lane) cell's selection inputs, independent of ``data/registry.json``'s
    own shape so a test can build any scenario without a registry fixture file."""

    repository: str
    lane: str
    platform: str
    accepted: bool
    known_failure_classes: tuple[str, ...] = ()
    pinned_upstream_revision: str = ""

    @property
    def key(self) -> tuple[str, str]:
        return (self.repository, self.lane)


def hash_workflow_files(
    repo_root: Path, workflow_files: Sequence[Path] = DEFAULT_WORKFLOW_FILES
) -> dict[str, str]:
    """``relative path -> sha256 hex`` for each tracked workflow file; ``"MISSING"`` when a file
    does not exist at ``repo_root`` (recorded, never silently skipped, so a later disappearance is
    itself a detectable mismatch)."""
    hashes: dict[str, str] = {}
    for relative in workflow_files:
        path = repo_root / relative
        try:
            data = path.read_bytes()
        except OSError:
            hashes[relative.as_posix()] = "MISSING"
            continue
        hashes[relative.as_posix()] = hashlib.sha256(data).hexdigest()
    return hashes


def select_fresh(
    cells: Sequence[CellInput], *, control_count: int = DEFAULT_CONTROL_COUNT
) -> dict[tuple[str, str], tuple[str, ...]]:
    """``(repository, lane) -> reasons`` for every cell selected FRESH; every cell not present in
    the returned mapping is REPLAYED. Deterministic: the same ``cells`` always produce the same
    selection, in any order they are given, because every rule orders its own candidates by
    ``repository`` before choosing."""
    selected: dict[tuple[str, str], list[str]] = {}

    def mark(cell: CellInput, reason: str) -> None:
        reasons = selected.setdefault(cell.key, [])
        if reason not in reasons:
            reasons.append(reason)

    # 1. every not-yet-ACCEPTED cell (mandatory, no cap).
    for cell in sorted(cells, key=lambda c: c.key):
        if not cell.accepted:
            mark(cell, "not_yet_accepted")

    # 2. every cell with a previously observed named failure class already in the backlog
    #    (mandatory, no cap).
    for cell in sorted(cells, key=lambda c: c.key):
        if cell.known_failure_classes:
            classes = ",".join(sorted(cell.known_failure_classes))
            mark(cell, f"known_failure_class:{classes}")

    # 3. at least one cell per distinct platform in data/registry.json. If a platform already has
    #    a selected cell (from rule 1 or 2), that cell also carries this reason, for audit; no
    #    extra cell is added. Otherwise the platform's alphabetically-first repository is added.
    by_platform: dict[str, list[CellInput]] = {}
    for cell in cells:
        by_platform.setdefault(cell.platform, []).append(cell)
    for platform in sorted(by_platform):
        ordered = sorted(by_platform[platform], key=lambda c: c.key)
        already_selected = [c for c in ordered if c.key in selected]
        representative = already_selected[0] if already_selected else ordered[0]
        mark(representative, f"platform_coverage:{platform}")

    # 4. a small, fixed number of difficulty-free positive controls: not already selected,
    #    already accepted, and carrying no known failure class. Deterministic order.
    controls = [
        cell
        for cell in sorted(cells, key=lambda c: c.key)
        if cell.key not in selected and cell.accepted and not cell.known_failure_classes
    ]
    for cell in controls[:control_count]:
        mark(cell, "positive_control")

    return {key: tuple(reasons) for key, reasons in selected.items()}


def build_manifest(
    cells: Sequence[CellInput],
    *,
    code_sha: str,
    repo_root: Path = REPO_ROOT,
    workflow_files: Sequence[Path] = DEFAULT_WORKFLOW_FILES,
    control_count: int = DEFAULT_CONTROL_COUNT,
) -> dict[str, Any]:
    """The fixed cohort/mode manifest, serialized once for both passes to read identically.

    ``code_sha`` and ``workflow_file_hashes`` apply to every cell alike (one frozen code state,
    one set of workflow-definition hashes, for the whole pass) and are hoisted to the top level
    rather than repeated per cell -- the same information, written once.
    """
    fresh = select_fresh(cells, control_count=control_count)
    cell_records = []
    for cell in sorted(cells, key=lambda c: c.key):
        reasons = fresh.get(cell.key, ())
        mode = MODE_FRESH if reasons else MODE_REPLAYED
        cell_records.append(
            {
                "repository": cell.repository,
                "lane": cell.lane,
                "mode": mode,
                "pinned_upstream_revision": cell.pinned_upstream_revision,
                "reasons": list(reasons),
            }
        )
    return {
        "code_sha": code_sha,
        "workflow_file_hashes": hash_workflow_files(repo_root, workflow_files),
        "cells": cell_records,
    }


def serialize_manifest(manifest: Mapping[str, Any], path: Path) -> Path:
    """Write ``manifest`` deterministically: identical inputs always produce byte-identical
    bytes, so pass 1 and pass 2 can diff their own manifest file as a freeze check too."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    return path


def load_manifest(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def cells_from_registry(
    registry_path: Path,
    *,
    lane: str = LANE_R,
    accepted_repositories: Iterable[str] = (),
    failure_classes: Mapping[str, Sequence[str]] | None = None,
    pinned_revisions: Mapping[str, str] | None = None,
) -> list[CellInput]:
    """Every active cell of ``data/registry.json`` (the ``platform`` field this manifest's
    platform-coverage rule needs) as a :class:`CellInput`, for the given ``lane``. The
    not-yet-ACCEPTED, backlog-failure-class and pinned-revision inputs are supplied by the
    caller -- this card builds the selection machinery, not the real acceptance/backlog read
    TC-030a's hosted pass performs."""
    data = json.loads(Path(registry_path).read_text(encoding="utf-8"))
    accepted = set(accepted_repositories)
    failure_classes = failure_classes or {}
    pinned_revisions = pinned_revisions or {}
    cells: list[CellInput] = []
    for entry in data.get("entries", []):
        if not entry.get("active"):
            continue
        repository = str(entry["repository"])
        cells.append(
            CellInput(
                repository=repository,
                lane=lane,
                platform=str(entry.get("platform", "")),
                accepted=repository in accepted,
                known_failure_classes=tuple(failure_classes.get(repository, ())),
                pinned_upstream_revision=pinned_revisions.get(repository, ""),
            )
        )
    return cells


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build the R46 frozen-code trust-proof's fixed cohort/mode manifest."
    )
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY_PATH)
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--lane", default=LANE_R)
    parser.add_argument("--code-sha", required=True)
    parser.add_argument("--accepted", nargs="*", default=[])
    parser.add_argument("--control-count", type=int, default=DEFAULT_CONTROL_COUNT)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    cells = cells_from_registry(
        args.registry, lane=args.lane, accepted_repositories=args.accepted
    )
    manifest = build_manifest(
        cells,
        code_sha=args.code_sha,
        repo_root=args.repo_root,
        control_count=args.control_count,
    )
    serialize_manifest(manifest, args.out)
    fresh_count = sum(1 for cell in manifest["cells"] if cell["mode"] == MODE_FRESH)
    print(
        f"wrote {args.out}: {len(cells)} cells, {fresh_count} FRESH, "
        f"{len(cells) - fresh_count} REPLAYED"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
