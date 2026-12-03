"""TC-032: record.py's own half of the canary-propagation fix -- ``CANARY_NOT_RUN`` (the
per-operator "not run" marker, never a silent ``False``), ``canary_mechanism_version`` (reuses
``candidate_sha256``'s own digest mechanism rather than inventing a second one) and the new
``AcceptanceRecord.mechanism_version`` field, all fail-closed by default like every other field
``build_record``/``AcceptanceRecord`` already has."""

from __future__ import annotations

from repo_presenter.acceptance.record import (
    CANARY_NOT_RUN,
    AcceptanceRecord,
    build_record,
    candidate_sha256,
    canary_mechanism_version,
)


# --- canary_mechanism_version: a digest identity for one CANARY_OPERATORS tuple -----------------


def test_canary_mechanism_version_is_stable_for_the_same_operator_tuple():
    assert canary_mechanism_version(("duplicate_paragraph",)) == canary_mechanism_version(("duplicate_paragraph",))


def test_canary_mechanism_version_differs_when_an_operator_is_added():
    before = canary_mechanism_version(("duplicate_paragraph",))
    after = canary_mechanism_version(("duplicate_paragraph", "a_new_operator"))
    assert before != after


def test_canary_mechanism_version_differs_on_order_too():
    """Two tuples with the same members in a different order are a different mechanism identity --
    this reuses ``candidate_sha256``'s own exact-bytes hashing, not a set-based one."""
    assert canary_mechanism_version(("a", "b")) != canary_mechanism_version(("b", "a"))


def test_canary_mechanism_version_reuses_candidate_sha256_not_a_second_mechanism():
    assert canary_mechanism_version(("x", "y")) == candidate_sha256(b"x|y")


def test_canary_mechanism_version_of_an_empty_tuple_never_raises():
    assert canary_mechanism_version(()) == candidate_sha256(b"")


# --- CANARY_NOT_RUN: a marker, never a silent False ----------------------------------------------


def test_canary_not_run_is_a_non_empty_string_marker():
    assert CANARY_NOT_RUN == "NOT_RUN"
    assert isinstance(CANARY_NOT_RUN, str) and CANARY_NOT_RUN


def test_canary_not_run_is_vacuously_caught_like_a_missing_canary_but_a_real_false_still_blocks():
    not_run = AcceptanceRecord(repository="org/widget", lane="L", canaries={"duplicate_paragraph": CANARY_NOT_RUN})
    assert not_run.canaries_caught is True
    missed = AcceptanceRecord(repository="org/widget", lane="L", canaries={"duplicate_paragraph": False})
    assert missed.canaries_caught is False
    mixed = AcceptanceRecord(
        repository="org/widget", lane="L",
        canaries={"duplicate_paragraph": CANARY_NOT_RUN, "other_operator": False},
    )
    assert mixed.canaries_caught is False


# --- AcceptanceRecord.mechanism_version: fails closed to "" like every other field --------------


def test_mechanism_version_defaults_to_empty_string():
    record = AcceptanceRecord(repository="org/widget", lane="L")
    assert record.mechanism_version == ""


def test_mechanism_version_is_an_explicit_field_not_derived_from_canaries():
    record = AcceptanceRecord(repository="org/widget", lane="L", canaries={}, mechanism_version="abc123")
    assert record.mechanism_version == "abc123"


def test_build_record_passes_mechanism_version_through_unmodified(tmp_path):
    version = canary_mechanism_version(("duplicate_paragraph",))
    record = build_record(
        "org/widget", "L",
        sealed=True, canaries={"duplicate_paragraph": True}, mechanism_version=version,
        calibration_path=tmp_path / "no_such_calibration.json",
        responsibility_path=tmp_path / "no_such_responsibility.json",
    )
    assert record.mechanism_version == version


def test_build_record_defaults_mechanism_version_to_empty_string_when_not_given(tmp_path):
    record = build_record(
        "org/widget", "L", sealed=True,
        calibration_path=tmp_path / "no_such_calibration.json",
        responsibility_path=tmp_path / "no_such_responsibility.json",
    )
    assert record.mechanism_version == ""
