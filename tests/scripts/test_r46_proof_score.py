"""TC-030: the R46 frozen-code trust-proof's per-property scorer.

Two tests here are the card's own falsifiers (negative_control targets these):

    * ``test_the_stated_counterexample_is_defeated`` -- an overall aggregate that clears 85%
      only because REPLAYED cells pad it, while the FRESH-mode subset does not, must still FAIL
      overall, even though the other four properties independently pass.
    * ``test_any_single_property_missing_evidence_fails_overall_independent_of_the_others`` --
      one property with no evidence at all fails the whole verdict, even with the other four
      passing cleanly.

Both rely on ``score_cohort``'s combinator being AND, never OR -- mutating it from ``all(`` to
``any(`` (the card's own negative control) must break both.
"""

from __future__ import annotations

from scripts.r46_proof_score import (
    MODE_FRESH,
    CellOutcome,
    score_cohort,
    score_proven_on_hosted_runner,
    score_reliable,
    score_repeatable,
    score_robust,
    score_universal,
)

MODE_REPLAYED = "REPLAYED"


def _sealed(repository: str, mode: str, *, hosted: bool = True, repeat: bool | None = True) -> CellOutcome:
    return CellOutcome(
        repository=repository, lane="R", mode=mode, sealed=True, hosted=hosted, repeat_sealed=repeat
    )


def _failed(repository: str, mode: str, *, hosted: bool = True, repeat: bool | None = False) -> CellOutcome:
    return CellOutcome(
        repository=repository, lane="R", mode=mode, sealed=False, hosted=hosted, repeat_sealed=repeat
    )


class TestScoreUniversal:
    def test_passes_when_overall_and_fresh_subset_both_clear_the_bar(self) -> None:
        cells = [_sealed(f"org/fresh-{i}", MODE_FRESH) for i in range(9)] + [
            _failed(f"org/fresh-bad-{i}", MODE_FRESH) for i in range(1)
        ]  # 9/10 fresh sealed = 90%

        result = score_universal(cells, threshold=0.85)

        assert result.passed

    def test_fails_when_fresh_subset_lags_even_if_overall_clears(self) -> None:
        # 2 FRESH cells, both fail (0%); 18 REPLAYED cells, all sealed (100%). Overall = 18/20 = 90%.
        fresh = [_failed(f"org/fresh-{i}", MODE_FRESH) for i in range(2)]
        replayed = [_sealed(f"org/replayed-{i}", MODE_REPLAYED) for i in range(18)]
        cells = fresh + replayed

        result = score_universal(cells, threshold=0.85)

        assert not result.passed
        assert result.has_evidence

    def test_no_fresh_cells_has_no_evidence(self) -> None:
        cells = [_sealed("org/replayed-only", MODE_REPLAYED)]

        result = score_universal(cells)

        assert not result.has_evidence
        assert not result.passed

    def test_empty_cohort_has_no_evidence(self) -> None:
        result = score_universal([])

        assert not result.has_evidence
        assert not result.passed


class TestScoreRobust:
    def test_passes_when_no_failure_halts_or_needs_new_code(self) -> None:
        cells = [_sealed("org/one", MODE_FRESH), _failed("org/two", MODE_FRESH)]

        result = score_robust(cells)

        assert result.passed

    def test_fails_when_a_failure_halts_another_cell(self) -> None:
        halting = CellOutcome(
            repository="org/halts-others",
            lane="R",
            mode=MODE_FRESH,
            sealed=False,
            halted_other_cells=True,
        )

        result = score_robust([halting])

        assert not result.passed

    def test_fails_when_recovery_needed_new_code(self) -> None:
        needs_code = CellOutcome(
            repository="org/needs-code",
            lane="R",
            mode=MODE_FRESH,
            sealed=False,
            needed_new_code_to_recover=True,
        )

        result = score_robust([needs_code])

        assert not result.passed


class TestScoreReliable:
    def test_fails_without_full_hosted_coverage(self) -> None:
        cells = [_sealed("org/one", MODE_FRESH, hosted=True), _sealed("org/two", MODE_FRESH, hosted=False)]

        result = score_reliable(cells)

        assert not result.has_evidence
        assert not result.passed

    def test_passes_with_a_high_hosted_seal_rate(self) -> None:
        cells = [_sealed(f"org/{i}", MODE_FRESH, hosted=True) for i in range(9)] + [
            _failed("org/bad", MODE_FRESH, hosted=True)
        ]

        result = score_reliable(cells, threshold=0.85)

        assert result.passed


class TestScoreRepeatable:
    def test_fails_without_any_repeat_pass(self) -> None:
        cells = [
            CellOutcome(repository="org/one", lane="R", mode=MODE_FRESH, sealed=True, repeat_sealed=None)
        ]

        result = score_repeatable(cells)

        assert not result.has_evidence

    def test_passes_when_the_repeat_pass_agrees_above_threshold(self) -> None:
        cells = [_sealed(f"org/{i}", MODE_FRESH, repeat=True) for i in range(9)] + [
            _sealed("org/disagrees", MODE_FRESH, repeat=False)
        ]

        result = score_repeatable(cells, threshold=0.90)

        assert result.passed

    def test_fails_when_the_repeat_pass_disagrees_below_threshold(self) -> None:
        cells = [_sealed(f"org/{i}", MODE_FRESH, repeat=True) for i in range(5)] + [
            _sealed(f"org/disagrees-{i}", MODE_FRESH, repeat=False) for i in range(5)
        ]

        result = score_repeatable(cells, threshold=0.90)

        assert not result.passed


class TestScoreProvenOnHostedRunner:
    def test_fails_when_only_a_subset_of_the_portfolio_ran_hosted(self) -> None:
        cells = [_sealed("org/one", MODE_FRESH, hosted=True)]

        result = score_proven_on_hosted_runner(cells, portfolio_size=39)

        assert not result.passed

    def test_passes_when_the_whole_portfolio_ran_hosted(self) -> None:
        cells = [_sealed(f"org/{i}", MODE_FRESH, hosted=True) for i in range(39)]

        result = score_proven_on_hosted_runner(cells, portfolio_size=39)

        assert result.passed


def _fully_passing_cohort(size: int = 20, fresh: int = 10) -> list[CellOutcome]:
    """Every property independently clears its own bar: FRESH and overall both >=85% sealed,
    no cell halts another or needs new code, every cell hosted, every cell's repeat agrees."""
    cells = []
    for i in range(fresh):
        cells.append(_sealed(f"org/fresh-{i}", MODE_FRESH))
    for i in range(size - fresh):
        cells.append(_sealed(f"org/replayed-{i}", MODE_REPLAYED))
    return cells


class TestScoreCohort:
    def test_a_fully_passing_cohort_passes_overall(self) -> None:
        cells = _fully_passing_cohort()

        result = score_cohort(cells, portfolio_size=len(cells))

        assert result.overall_pass
        assert result.reasons == ()

    def test_the_stated_counterexample_is_defeated(self) -> None:
        """The plan's own stated counterexample: overall aggregate clears 85% (padded by
        REPLAYED cells that are already known to seal) while the FRESH-mode subset does not --
        and every OTHER property independently passes. The scorer must still fail overall."""
        fresh = [_failed(f"org/fresh-{i}", MODE_FRESH) for i in range(2)]  # 0% FRESH
        replayed = [_sealed(f"org/replayed-{i}", MODE_REPLAYED) for i in range(18)]  # 100% REPLAYED
        cells = fresh + replayed  # overall = 18/20 = 90%, clears 85% on aggregate alone

        universal = score_universal(cells)
        assert universal.has_evidence and not universal.passed  # the property itself catches it

        result = score_cohort(cells, portfolio_size=len(cells))

        assert not result.overall_pass
        assert any(reason.startswith("universal:") for reason in result.reasons)

    def test_any_single_property_missing_evidence_fails_overall_independent_of_the_others(
        self,
    ) -> None:
        """Four properties pass cleanly; only ``repeatable`` has zero evidence (no repeat pass
        recorded at all -- every other field stays exactly as the fully-passing cohort's). The
        overall verdict must still fail."""
        cells = [
            CellOutcome(
                repository=c.repository,
                lane=c.lane,
                mode=c.mode,
                sealed=c.sealed,
                hosted=c.hosted,
                repeat_sealed=None,  # strips only the repeat-pass evidence
            )
            for c in _fully_passing_cohort()
        ]

        repeatable = score_repeatable(cells)
        assert not repeatable.has_evidence
        universal = score_universal(cells)
        robust = score_robust(cells)
        reliable = score_reliable(cells)
        proven = score_proven_on_hosted_runner(cells, portfolio_size=len(cells))
        assert universal.passed and robust.passed and reliable.passed and proven.passed

        result = score_cohort(cells, portfolio_size=len(cells))

        assert not result.overall_pass
        assert any(reason.startswith("repeatable:") for reason in result.reasons)

    def test_reasons_are_empty_exactly_when_overall_passes(self) -> None:
        passing = score_cohort(_fully_passing_cohort(), portfolio_size=20)
        failing = score_cohort([], portfolio_size=0)

        assert passing.overall_pass and passing.reasons == ()
        assert not failing.overall_pass and failing.reasons != ()
