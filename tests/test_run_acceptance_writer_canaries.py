"""TC-032: fix the canary-propagation gap (HP-003/PH-18/A-14) with exact artifact binding.

``case_evidence()`` must carry the matched seal's OWN ``manifest.json`` ``canaries`` field into
``CaseEvidence`` (never a hardcoded ``{}``); ``build_records_document`` must write that real value,
bound to the bytes actually audited by the SAME digest mechanism ``acceptance.record.
acceptance_binding`` already uses for ``candidate_sha256`` -- never by revision match alone. A
record whose matched seal is a DIFFERENT revision of the same (repository, lane) than the one
actually audited (the aspose-pdf-foss/Aspose.PDF-FOSS-for-Cpp cross-revision case named in the
register) is bound ``DIGEST_MISMATCH``, not silently accepted. Zero model calls, zero network."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

from repo_presenter.acceptance.record import (
    CANARY_NOT_RUN,
    CONTENT_BOUND,
    DIGEST_MISMATCH,
    REVISION_ONLY,
    canary_mechanism_version,
)
from repo_presenter.acceptance.audit.seed import CLEAN_SHAPE
from repo_presenter.core.state.bundle_store import SealRecord
from repo_presenter.readme.bundle.seal import CANARY_OPERATORS
from tests.readme.composition.synthetic import make_facts

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("run_acceptance_writer", ROOT / "scripts" / "run_acceptance_writer.py")
writer = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = writer
_SPEC.loader.exec_module(writer)

REPO = "aspose-pdf-foss/Aspose.PDF-FOSS-for-Cpp"
REVISION = "a" * 40
SEALED_README = "# Widget\n\nSome real content.\n"


def _write_bundle(tmp_path: Path, *, with_canaries_key: bool, canaries: dict | None = None,
                   write_manifest: bool = True, readme: str = SEALED_README) -> Path:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "README.md").write_text(readme, encoding="utf-8")
    (bundle / "facts.json").write_text(make_facts().to_json(), encoding="utf-8")
    manifest: dict = {"schema_version": 2, "lane": "L", "repository": REPO, "revision": REVISION, "state": "ACCEPTED"}
    if with_canaries_key:
        manifest["canaries"] = canaries if canaries is not None else {}
    if write_manifest:
        (bundle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return bundle


def _seal(bundle: Path, revision: str = REVISION) -> SealRecord:
    return SealRecord(
        repository=REPO, lane="L", commit="c" * 40, revision=revision,
        manifest_state="ACCEPTED", dependencies={}, review=None,
        readme=(bundle / "README.md").read_bytes(), bundle=bundle,
    )


def _entry(case_id: str = "case1", revision: str = REVISION) -> dict:
    return {"case_id": case_id, "repository": REPO, "lane": "L", "revision": revision}


# --- case_evidence(): the real mechanism, reading the matched seal's own manifest.json ----------


def test_case_evidence_carries_the_matched_seals_real_canaries_value_not_a_hardcoded_empty_dict(tmp_path):
    bundle = _write_bundle(tmp_path, with_canaries_key=True, canaries={"duplicate_paragraph": True})
    history = {(REPO, "L"): [_seal(bundle)]}
    found = writer.case_evidence([_entry()], history, {(REPO, "L"): (REVISION, True)})
    assert found["case1"].canaries == {"duplicate_paragraph": True}


def test_case_evidence_canaries_is_empty_when_the_matched_seal_predates_the_mechanism(tmp_path):
    """The manifest itself is readable but carries no "canaries" key at all -- sealed before
    ``candidate_canaries`` existed. Never invented as ``True``."""
    bundle = _write_bundle(tmp_path, with_canaries_key=False)
    history = {(REPO, "L"): [_seal(bundle)]}
    found = writer.case_evidence([_entry()], history, {(REPO, "L"): (REVISION, True)})
    assert found["case1"].canaries == {}


def test_case_evidence_canaries_is_empty_when_manifest_json_cannot_be_read(tmp_path):
    bundle = _write_bundle(tmp_path, with_canaries_key=True, canaries={"duplicate_paragraph": True},
                           write_manifest=False)
    history = {(REPO, "L"): [_seal(bundle)]}
    found = writer.case_evidence([_entry()], history, {(REPO, "L"): (REVISION, True)})
    assert found["case1"].canaries == {}


# --- build_records_document(): the real per-case canaries value, bound by digest ----------------


def _manifest_row(case_id: str = "case1") -> list[dict]:
    return [{"candidate_id": case_id, "shape": CLEAN_SHAPE}]


def _case_index(case_id: str = "case1", revision: str = REVISION) -> list[dict]:
    return [_entry(case_id, revision)]


def _recert(revision: str = REVISION) -> dict:
    return {(REPO, "L"): (revision, True)}


def _evidence(canaries: dict, sealed: str = SEALED_README) -> dict:
    return {
        "case1": writer.CaseEvidence(
            lane="L", facts=None, sealed=sealed, derived=frozenset(), certified=True, canaries=canaries,
        )
    }


def test_a_record_with_a_real_bound_canaries_value_carries_that_exact_value_not_empty():
    evidence = _evidence({"duplicate_paragraph": True})
    audited = {"case1": SEALED_README.encode("utf-8")}
    doc = writer.build_records_document(
        "1", _case_index(), _manifest_row(), [], _recert(), audited=audited, evidence=evidence,
    )
    rec = doc["records"][0]
    assert rec["canaries"] == {"duplicate_paragraph": True}
    assert rec["canary_binding"] == CONTENT_BOUND
    assert rec["mechanism_version"] == canary_mechanism_version(CANARY_OPERATORS)


def test_a_matched_seal_of_other_bytes_is_bound_digest_mismatch_not_silently_accepted():
    """The PDF C++ cross-revision case: the seal case_evidence() matched does not carry the exact
    bytes the auditor actually read (``seal_matching_text`` picks the CLOSEST seal when none is
    exact). The record must say DIGEST_MISMATCH and must NOT carry that seal's own canaries value
    as if it described the audited bytes."""
    evidence = _evidence({"duplicate_paragraph": True}, sealed=SEALED_README)
    audited = {"case1": b"# A completely different README of another revision\n"}
    doc = writer.build_records_document(
        "1", _case_index(), _manifest_row(), [], _recert(), audited=audited, evidence=evidence,
    )
    rec = doc["records"][0]
    assert rec["canary_binding"] == DIGEST_MISMATCH
    assert rec["canaries"] == {op: CANARY_NOT_RUN for op in CANARY_OPERATORS}


def test_an_operator_the_matched_seal_never_ran_is_not_run_never_a_silent_false():
    evidence = _evidence({})  # content-bound, but this operator predates the seal / admitted no mutation
    audited = {"case1": SEALED_README.encode("utf-8")}
    doc = writer.build_records_document(
        "1", _case_index(), _manifest_row(), [], _recert(), audited=audited, evidence=evidence,
    )
    rec = doc["records"][0]
    assert rec["canary_binding"] == CONTENT_BOUND
    assert rec["canaries"] == {op: CANARY_NOT_RUN for op in CANARY_OPERATORS}
    # NOT_RUN is truthy -- vacuously consistent with "nothing was missed", never coerced to False
    assert all(rec["canaries"].values())


def test_no_matched_seal_at_all_never_silently_accepts_a_canaries_value():
    audited = {"case1": b"whatever bytes"}
    doc = writer.build_records_document(
        "1", _case_index(), _manifest_row(), [], _recert(), audited=audited, evidence={},
    )
    rec = doc["records"][0]
    assert rec["canaries"] == {op: CANARY_NOT_RUN for op in CANARY_OPERATORS}
    assert rec["canary_binding"] != CONTENT_BOUND


def test_no_audited_bytes_available_is_revision_only_never_content_bound():
    evidence = _evidence({"duplicate_paragraph": True})
    doc = writer.build_records_document(
        "1", _case_index(), _manifest_row(), [], _recert(), audited={}, evidence=evidence,
    )
    rec = doc["records"][0]
    assert rec["canary_binding"] == REVISION_ONLY
    assert rec["canaries"] == {op: CANARY_NOT_RUN for op in CANARY_OPERATORS}


def test_mechanism_version_is_detectable_against_a_future_operator_addition(monkeypatch):
    before = writer.build_records_document(
        "1", _case_index(), _manifest_row(), [], _recert(), audited={}, evidence={},
    )["records"][0]["mechanism_version"]
    monkeypatch.setattr(writer, "CANARY_OPERATORS", (*writer.CANARY_OPERATORS, "a_new_operator"))
    after = writer.build_records_document(
        "1", _case_index(), _manifest_row(), [], _recert(), audited={}, evidence={},
    )["records"][0]["mechanism_version"]
    assert before != after


def test_every_record_in_the_batch_shares_the_same_mechanism_version():
    manifest = [{"candidate_id": "c0", "shape": CLEAN_SHAPE}, {"candidate_id": "c1", "shape": CLEAN_SHAPE}]
    case_index = [_entry("c0"), _entry("c1")]
    doc = writer.build_records_document("1", case_index, manifest, [], _recert(), audited={}, evidence={})
    versions = {r["mechanism_version"] for r in doc["records"]}
    assert versions == {canary_mechanism_version(CANARY_OPERATORS)}
