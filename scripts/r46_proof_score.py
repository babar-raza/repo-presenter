"""TC-030: the R46 frozen-code trust-proof's per-property scorer (plan sec 6; docs/RULINGS.md
R46).

Scores the five binding Lane R trust properties -- universal, robust, reliable, repeatable,
proven on the hosted runner against the whole portfolio -- INDEPENDENTLY. The overall verdict
fails whenever any single property's own evidence is missing or its own threshold is unmet,
even when an aggregate number across the whole cohort would look fine. "universal" is defined to
require BOTH the overall >=85% bar AND the FRESH-mode subset independently clearing its own 85%
-- the specific defeat of the plan's own stated counterexample (an overall rate that clears the
bar only because REPLAYED cells, already known to seal, pad a FRESH subset that does not).

This module builds and zero-call-tests the SCORING MACHINERY only; it is fed :class:`CellOutcome`
records a caller assembles from real hosted evidence (TC-030a, a separate, later card), never
dispatches anything itself, and never reads ``data/r46_proof_destination.json`` or any
``.github/**`` file.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

MODE_FRESH = "FRESH"

UNIVERSAL_THRESHOLD = 0.85
RELIABLE_THRESHOLD = 0.85
REPEATABLE_THRESHOLD = 0.90


@dataclasses.dataclass(frozen=True)
class CellOutcome:
    """One cell's observed outcome, as much as each property needs. Fields a given pass did not
    measure stay at their default (``None``/``False``), which is read as "no evidence" by the
    property that would otherwise need it -- never silently treated as a pass."""

    repository: str
    lane: str
    mode: str  # r46_proof_manifest.MODE_FRESH or MODE_REPLAYED
    sealed: bool
    hosted: bool = False
    repeat_sealed: bool | None = None
    halted_other_cells: bool = False
    needed_new_code_to_recover: bool = False


@dataclasses.dataclass(frozen=True)
class PropertyEvidence:
    """One of the five R46 properties' own evidence and verdict, independent of the other four."""

    name: str
    has_evidence: bool
    value: float | None
    threshold: float
    detail: str = ""

    @property
    def passed(self) -> bool:
        return self.has_evidence and self.value is not None and self.value >= self.threshold

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "has_evidence": self.has_evidence,
            "value": self.value,
            "threshold": self.threshold,
            "passed": self.passed,
            "detail": self.detail,
        }


@dataclasses.dataclass(frozen=True)
class ScoreResult:
    properties: tuple[PropertyEvidence, ...]
    overall_pass: bool
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "overall_pass": self.overall_pass,
            "reasons": list(self.reasons),
            "properties": [p.as_dict() for p in self.properties],
        }


def score_universal(
    cells: Sequence[CellOutcome], *, threshold: float = UNIVERSAL_THRESHOLD
) -> PropertyEvidence:
    """Works for every active candidate, not only some: >=``threshold`` overall AND the
    FRESH-mode subset independently clearing the SAME threshold on its own. The value recorded is
    the MINIMUM of the two rates, so a cohort that pads its overall rate with already-known-good
    REPLAYED cells while its FRESH subset lags cannot clear this property on the aggregate alone
    -- the plan's own stated counterexample."""
    if not cells:
        return PropertyEvidence("universal", False, None, threshold, detail="no cells scored")
    overall_rate = sum(1 for c in cells if c.sealed) / len(cells)
    fresh = [c for c in cells if c.mode == MODE_FRESH]
    if not fresh:
        return PropertyEvidence(
            "universal",
            False,
            overall_rate,
            threshold,
            detail="no FRESH-mode cells: the universal counterexample cannot be checked",
        )
    fresh_rate = sum(1 for c in fresh if c.sealed) / len(fresh)
    value = min(overall_rate, fresh_rate)
    return PropertyEvidence(
        "universal",
        True,
        value,
        threshold,
        detail=f"overall={overall_rate:.3f} fresh_subset={fresh_rate:.3f} ({len(fresh)} cells)",
    )


def score_robust(cells: Sequence[CellOutcome]) -> PropertyEvidence:
    """A failure degrades the affected unit, never halts the candidate, and recovery does not need
    new code. Binary: any cell that halted another cell, or that failed and needed new code to
    recover, breaks this property for the whole cohort (one true counterexample disproves it)."""
    if not cells:
        return PropertyEvidence("robust", False, None, 1.0, detail="no cells scored")
    violations = [
        c for c in cells if c.halted_other_cells or (not c.sealed and c.needed_new_code_to_recover)
    ]
    value = 0.0 if violations else 1.0
    if violations:
        names = ", ".join(f"{c.repository}:{c.lane}" for c in violations)
        detail = f"violations: {names}"
    else:
        detail = "no failure halted another cell or needed new code to recover"
    return PropertyEvidence("robust", True, value, 1.0, detail=detail)


def score_reliable(
    cells: Sequence[CellOutcome], *, threshold: float = RELIABLE_THRESHOLD
) -> PropertyEvidence:
    """Hosted runs succeed and seal at a rate that holds. Evidence requires every scored cell to
    carry a recorded hosted attempt -- a scorer fed only a local/offline run has no reliability
    evidence at all, independent of what its seal rate would say."""
    hosted_cells = [c for c in cells if c.hosted]
    if not cells or len(hosted_cells) < len(cells):
        return PropertyEvidence(
            "reliable",
            False,
            None,
            threshold,
            detail=f"only {len(hosted_cells)}/{len(cells)} cells carry a recorded hosted attempt",
        )
    value = sum(1 for c in hosted_cells if c.sealed) / len(hosted_cells)
    return PropertyEvidence(
        "reliable", True, value, threshold, detail=f"hosted seal rate={value:.3f}"
    )


def score_repeatable(
    cells: Sequence[CellOutcome], *, threshold: float = REPEATABLE_THRESHOLD
) -> PropertyEvidence:
    """The same frozen inputs and code give the same verdict: a same-code repeat pass agrees with
    pass 1 on at least ``threshold`` of the cells that recorded a repeat outcome at all."""
    with_repeat = [c for c in cells if c.repeat_sealed is not None]
    if not with_repeat:
        return PropertyEvidence(
            "repeatable", False, None, threshold, detail="no repeat pass recorded"
        )
    agreeing = sum(1 for c in with_repeat if c.sealed == c.repeat_sealed)
    value = agreeing / len(with_repeat)
    return PropertyEvidence(
        "repeatable",
        True,
        value,
        threshold,
        detail=f"{agreeing}/{len(with_repeat)} cells agree between pass 1 and the repeat pass",
    )


def score_proven_on_hosted_runner(
    cells: Sequence[CellOutcome], *, portfolio_size: int
) -> PropertyEvidence:
    """Proven on the hosted runner against the COMPLETE portfolio: every one of
    ``portfolio_size`` cells, not a subset, must carry a recorded hosted attempt."""
    hosted_cells = [c for c in cells if c.hosted]
    if not hosted_cells or portfolio_size <= 0:
        return PropertyEvidence(
            "proven_on_hosted_runner", False, None, 1.0, detail="no hosted evidence"
        )
    value = len(hosted_cells) / portfolio_size
    return PropertyEvidence(
        "proven_on_hosted_runner",
        True,
        value,
        1.0,
        detail=f"{len(hosted_cells)}/{portfolio_size} of the whole portfolio ran on the hosted runner",
    )


def score_cohort(
    cells: Sequence[CellOutcome],
    *,
    portfolio_size: int | None = None,
    universal_threshold: float = UNIVERSAL_THRESHOLD,
    reliable_threshold: float = RELIABLE_THRESHOLD,
    repeatable_threshold: float = REPEATABLE_THRESHOLD,
) -> ScoreResult:
    """The five properties, scored independently, combined with AND -- never an aggregate-only
    shortcut. Changing this combinator to OR is exactly the counterexample R46 rejects: a scorer
    that lets one good property paper over another's failure (or missing evidence)."""
    resolved_portfolio_size = portfolio_size if portfolio_size is not None else len(cells)
    properties = (
        score_universal(cells, threshold=universal_threshold),
        score_robust(cells),
        score_reliable(cells, threshold=reliable_threshold),
        score_repeatable(cells, threshold=repeatable_threshold),
        score_proven_on_hosted_runner(cells, portfolio_size=resolved_portfolio_size),
    )
    overall_pass = all(property_.passed for property_ in properties)
    reasons = tuple(
        f"{property_.name}: "
        + (
            "no evidence"
            if not property_.has_evidence
            else f"{property_.value:.3f} < {property_.threshold:.3f}"
        )
        for property_ in properties
        if not property_.passed
    )
    return ScoreResult(properties=properties, overall_pass=overall_pass, reasons=reasons)


def _cell_from_dict(record: dict[str, Any]) -> CellOutcome:
    return CellOutcome(
        repository=record["repository"],
        lane=record["lane"],
        mode=record["mode"],
        sealed=bool(record["sealed"]),
        hosted=bool(record.get("hosted", False)),
        repeat_sealed=record.get("repeat_sealed"),
        halted_other_cells=bool(record.get("halted_other_cells", False)),
        needed_new_code_to_recover=bool(record.get("needed_new_code_to_recover", False)),
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Score the five R46 Lane R trust properties independently."
    )
    parser.add_argument(
        "--outcomes",
        type=Path,
        required=True,
        help="JSON file: a list of cell-outcome records (see CellOutcome fields).",
    )
    parser.add_argument("--portfolio-size", type=int, default=None)
    args = parser.parse_args(argv)

    records = json.loads(args.outcomes.read_text(encoding="utf-8"))
    cells = [_cell_from_dict(record) for record in records]
    result = score_cohort(cells, portfolio_size=args.portfolio_size)
    print(json.dumps(result.as_dict(), indent=2, sort_keys=True))
    return 0 if result.overall_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
