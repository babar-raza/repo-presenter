"""TC-033: Words Java Lane R's recurring ``duplicate_paragraph`` finding (A-4) survives BL-896.

R28 check (binding, done before writing this test): Words Java is a machine port of Words .NET,
so the first suspect was a port-awareness gap in ``extractors/platforms/java.py`` -- a Java-ism
(an overload, a boxed-type variant, a translated example) that the extraction/rendering path turns
into text the degrade's keying fails to recognize as the same logical unit as its .NET-ported
twin. Reading ``java.py`` end to end found no such mechanism: nothing there composes README prose
or produces paragraph-level text at all (it only emits ``public_symbol``/``package``/dependency
facts, cleans Javadoc markup, and reads format-dispatch declarations). The ``duplicate_paragraph``
finding is produced and resolved purely at the composition/degrade layer
(``review.independent_reviewer.duplicate_paragraph_rule`` on the rendered README text,
``must_correct._withhold_flagged`` on the authored units), which is platform-agnostic. So this is
not a port-awareness gap; it is a degrade-logic bug, fixed in ``must_correct.py`` only (R28
checked and ruled out; ``java.py`` is untouched).

No stored failing seal/facts bundle for hosted run 45987700340 (or BL-896's own 45337646762) is
available in this worktree to replay (``candidates/`` holds no Words Java checkout; the decision
log carries no run artifact, only the one quoted line BL-896's own commit message gives:
"the paragraph occurs 2 times", "The primary entry point is `Document` ... The library ships 1566
public types organized into 36 modules."). The shape below is reasoned from the real code path
BL-896 (commit eb265a57) touched, with the same real paragraph text its own regression test uses
(``test_degrade_duplicate_authored_bl896.py``), not a synthetic placeholder: the one structural
difference BL-896's test never covers is an ``opening`` unit among the duplicate's owners that is
not first in the authoring stage's own unit-generation order (that order is not the README's
rendered position -- the renderer re-sorts by ``section_order`` before printing, see
``renderer.without_repeated_paragraphs``). The opening is the one slot ``_withhold_flagged`` can
never drop (no fallback text, no capability/hub/type release, explicitly excluded from
``duplicate_unit_dropped``), so BL-896's own "keep whichever owner is first in that list" leaves
both the opening and the kept-by-position unit printed whenever the opening is not first --
reproducing "still FAILED_INTERNAL ... duplicate_paragraph" after BL-896 merged, same run class,
same hour.
"""

from __future__ import annotations

from typing import Any

from repo_presenter.readme.validation.must_correct import ClaimFlag, degrade_claims
from tests.readme.repair.test_accounting import _dispositions, _facts, _plan

#: BL-896's own real paragraph (hosted Words Java Lane R run 45337646762).
PARAGRAPH = (
    "The primary entry point is Document, loaded from a file or stream or created empty, and edited through "
    "its node tree or the cursor-based DocumentBuilder. The library ships 1566 public types in 36 modules."
)


def _units_opening_not_first(first: str, second: str) -> dict[str, Any]:
    """The opening owns the duplicate but is second in generation order (BL-896 never covers
    this: its own fixture puts the kept unit first by construction)."""
    return {
        "units": [
            {"section": "api_reference", "slot": "intro", "text": first, "fact_ids": []},
            {"section": "opening", "slot": "opening", "text": second, "fact_ids": []},
        ],
        "omitted": [],
    }


def _degrade(units: dict[str, Any], readme: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    flag = ClaimFlag(PARAGRAPH, "the candidate prints the same prose paragraph more than once", "duplicate_paragraph")
    _plan_out, out, _disp, records = degrade_claims(
        _plan(), units, _dispositions(), [flag], _facts(), readme=readme
    )
    return out, records


def test_opening_stays_when_it_is_not_first_in_generation_order() -> None:
    """The real failing shape: ``api_reference.intro`` is first in the units list, ``opening`` is
    second, and both print the duplicated paragraph. Before this fix, BL-896's keying kept
    whichever owner came first in that list (``intro``) and left ``opening`` ``refused`` (no lever
    can drop it), so both stayed printed and the finding never cleared. The fix keeps exactly the
    ``opening`` copy -- the one slot with no drop lever -- and drops the other."""
    readme = f"## A\n\n{PARAGRAPH}\n\n## B\n\n{PARAGRAPH}\n"
    out, records = _degrade(_units_opening_not_first(PARAGRAPH, PARAGRAPH), readme)
    assert [u["slot"] for u in out["units"]] == ["opening"]
    assert [r["action"] for r in records] == ["duplicate_unit_dropped"]
    assert records[0]["slot"] == "intro"


def test_opening_first_in_generation_order_is_unaffected() -> None:
    """BL-896's own order (the kept unit already first) keeps behaving exactly as before: this is
    a no-op for the common case, proving the fix is additive, not a rewrite of BL-896's rule."""
    units = {
        "units": [
            {"section": "overview", "slot": "summary", "text": PARAGRAPH, "fact_ids": []},
            {"section": "api_reference", "slot": "intro", "text": PARAGRAPH, "fact_ids": []},
        ],
        "omitted": [],
    }
    readme = f"## A\n\n{PARAGRAPH}\n\n## B\n\n{PARAGRAPH}\n"
    out, records = _degrade(units, readme)
    assert [u["slot"] for u in out["units"]] == ["summary"]
    assert [r["action"] for r in records] == ["duplicate_unit_dropped"]
    assert records[0]["slot"] == "intro"
