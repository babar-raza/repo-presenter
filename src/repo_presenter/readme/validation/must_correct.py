"""BC-18: a false claim the findings register owes a correction for is no longer printed.

The register (``readme_findings``) holds, per repository, the exact README text an independent
reviewer confirmed false (``quote``) and the one sentence of what the source says (``truth``).
Nothing in the pipeline used to force the candidate to stop printing it: a Lane R candidate could
seal with the claim intact. This check fails while an OPEN Lane R row's quote is still in the
rendered README, and names where it is printed so the existing per-unit S4 patch (an inherited unit,
``repair/loop.py::_repair_reconciliation``) or per-section S6 repair (an authored section) is handed
the quote and the truth as its instruction.

No recurrence (owner, 2026-11-13: "an already caught problem should not reappear"): every quoted
row of the repository whose route is the candidate's lane is a permanent regression check, OPEN or
RESOLVED (``readme_findings.regression_rows``); only a row recorded as refuted (``is_refuted``: its
claim was true after all) never blocks. An OPEN row keeps its repair instruction and citation; a
RESOLVED row that is printed again is handed its stored truth as the instruction (it is not
citable -- the citation lookup stays OPEN-only). A Lane L candidate is held only to ``lane_l``-route
rows, a Lane R candidate only to ``lane_r``-route rows.

It is a no-op -- and so changes no existing seal's outcome -- when the register is missing, empty or
unreadable for the repository, or when no such row carries a quote.

The confirmed row is itself the evidence this check trusts, so a repair answering it may cite the
row (``FindingRecord.citation_id``, ``finding:<hex>``) wherever a disposition cites a fact:
CORRECT_WITH_EVIDENCE on prose, or a code block kept as written whose printed form then leaves
out exactly the lines that print the row's quote (``without_quoted_lines``). Measured (hosted Lane
R, 2026-11-13): PSD .NET run 43419183454 (a paragraph answered CORRECT_WITH_EVIDENCE with no fact
to cite) and Cells Java run 43419171411 (``mvn javadoc:javadoc   # generates
docs/apidocs/index.html`` inside a block of true build commands) were both unrepairable because
the repair had nothing it was allowed to cite. ``open_finding_citations`` is the one lookup every
reader of such a citation uses (binding, placement, BC-08, BC-17, the reviewer), and it admits only
OPEN rows of the repository being judged that carry a quote -- the rows this check enforces.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from repo_presenter.readme.validation.failures import Candidate, Failure
from repo_presenter.readme.validation.text import section_texts
from repo_presenter.readme.validation.units import placements_of
from repo_presenter.readme_findings import (
    CITATION_PREFIX,
    DEFAULT_FINDINGS_PATH,
    LANE_L,
    LANE_R,
    STATUS_OPEN,
    FindingRecord,
    FindingsRegisterError,
    must_correct_rows,
    read_findings,
    regression_rows,
)


def _squash(text: str) -> str:
    return " ".join(text.split())


_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def prints_quote(text: str, quote: str) -> bool:
    """Whether ``text`` prints ``quote`` (both squashed): as written, or with its markdown links
    reduced to their labels (``flat_squash``), the two ways the README can print a kept unit."""
    wanted = _squash(quote)
    return bool(wanted) and (wanted in _squash(text) or wanted in flat_squash(text))


def flat_squash(text: str) -> str:
    """``text`` squashed, with each markdown link reduced to its label: the README prints a kept
    unit's link as its label when its target is not printable (Words .NET ``013.paragraph``:
    "(see [the story](#the-story-behind-this-code) below)" reads "(see the story below)"), and a
    register quote is that printed text (BL-210)."""
    return _squash(_MD_LINK.sub(r"\1", text))


#: The rationale ``reconciliation.dispositions._fold_register_omitted_units`` writes on an
#: inherited unit it omits citing the findings register rows that refute it (audit O4, BL-088).
#: The register row is the recorded R14 decision; BC-17 (``parity_gate.disposition_is_non_loss``),
#: live_readme_loss (an accounting disposition with a cited row) and S4's own coverage self-audit
#: (``_omission_gap``) all read this marker plus the citation, so they cannot disagree.
REGISTER_OMITTED_RATIONALE = "Omitted citing the findings register, which confirms it false: "


def is_register_omission(entry: Mapping[str, Any], path: Path | None = None) -> bool:
    """Whether a disposition is an omission on the findings register's evidence: OMIT_UNSUPPORTED,
    the fold's own rationale, and at least one cited OPEN register row that carries a quote."""
    return (
        entry.get("disposition") == "OMIT_UNSUPPORTED"
        and str(entry.get("rationale") or "").startswith(REGISTER_OMITTED_RATIONALE)
        and bool(cited_finding_quotes(entry.get("fact_ids") or (), None, path))
    )


def open_finding_citations(
    repository: str | None, path: Path | None = None
) -> dict[str, FindingRecord]:
    """Every citable register row, by its ``citation_id``: the OPEN Lane R rows that carry a
    quote, of ``repository`` (or of every repository when it is ``None`` -- the ID already embeds
    its repository, so a reader without one, the parity gate's sealed view, cannot mistake it).
    A missing or unreadable register cites nothing."""
    register = path if path is not None else DEFAULT_FINDINGS_PATH
    try:
        if repository is not None:
            rows = must_correct_rows(repository, register)
        else:
            rows = [
                row
                for row in read_findings(register)
                if row.route == LANE_R and row.status == STATUS_OPEN and row.quote
            ]
    except (OSError, ValueError, FindingsRegisterError):
        return {}
    return {row.citation_id(): row for row in rows}


def cited_finding_quotes(
    fact_ids: Iterable[object], repository: str | None, path: Path | None = None
) -> list[str]:
    """The quotes of the OPEN register rows ``fact_ids`` cite; empty (and the register unread)
    when none of them is a register citation."""
    cited = [str(fid) for fid in fact_ids if str(fid).startswith(CITATION_PREFIX)]
    if not cited:
        return []
    rows = open_finding_citations(repository, path)
    return [rows[fid].quote for fid in cited if fid in rows]


#: The key of a disposition row that records text of its kept inherited unit the last-resort degrade
#: withholds (BL-562): the row, item or sentence a blocking check flags as unsupported, a list of
#: quotes. It is the recorded R14 decision for exactly that text, read wherever a cited findings-register
#: row is read (``withheld_quotes``), so placement, BC-17 and the reviewer cannot disagree about it.
DEGRADE_WITHHELD_KEY = "degrade_withheld"


def withheld_quotes(
    entry: Mapping[str, Any], repository: str | None, path: Path | None = None
) -> list[str]:
    """Every quote a kept unit's disposition withholds on a recorded decision: the OPEN findings-register
    rows its ``fact_ids`` cite (``cited_finding_quotes``) and the text the last-resort degrade withheld
    from it (``DEGRADE_WITHHELD_KEY``, BL-562). Empty for a row that records neither."""
    quotes = cited_finding_quotes(entry.get("fact_ids") or (), repository, path)
    recorded = entry.get(DEGRADE_WITHHELD_KEY) or ()
    quotes.extend(str(q) for q in recorded if str(q).strip())
    return quotes


def quoted_lines(text: str, quotes: Collection[str]) -> list[int]:
    """The indexes of the lines inside ``text``'s code fence that print one of ``quotes`` (both
    whitespace-squashed, as BC-18 matches). The fence lines themselves never count."""
    wanted = [_squash(quote) for quote in quotes if _squash(quote)]
    if not wanted:
        return []
    lines = text.split("\n")
    return [
        index
        for index, line in enumerate(lines)
        if not line.lstrip().startswith(("```", "~~~"))
        and any(quote in _squash(line) for quote in wanted)
    ]


def without_quoted_lines(text: str, quotes: Collection[str]) -> str:
    """A kept code block's printed form without the lines a cited register row confirms false.
    Unchanged when no line prints a quote, or when every line of the block's body does (nothing
    would be left to keep: that block is withheld, not kept)."""
    drop = set(quoted_lines(text, quotes))
    if not drop:
        return text
    lines = text.split("\n")
    body = [
        index
        for index, line in enumerate(lines)
        if line.strip() and not line.lstrip().startswith(("```", "~~~"))
    ]
    if set(body) <= drop:
        return text
    return "\n".join(line for index, line in enumerate(lines) if index not in drop)


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z`\[(*_])")


def without_quoted_sentences(text: str, quotes: Collection[str], *, plain: bool = False) -> str:
    """A kept paragraph's printed form without the sentences that print a cited register row's
    quote (the shortest run of consecutive sentences holding it, whitespace-squashed as BC-18
    matches). Every other sentence is printed exactly as written. Unchanged when no sentence run
    holds a quote, or when the quote takes the whole paragraph (that unit is withheld, not kept).

    ``plain`` also matches a quote whose code-span backticks were left out (the degrade's flags compare
    ``_plain`` text, BL-562): an authored sentence printed with ``Layer`` in backticks is the sentence a
    quote naming ``Layer`` flags."""
    wanted = [_squash(quote) for quote in quotes if _squash(quote)]
    if not wanted:
        return text
    cuts = [0, *(match.end() for match in _SENTENCE_END.finditer(text))]
    spans = [(start, end) for start, end in zip(cuts, [*cuts[1:], len(text)])]
    drop: set[int] = set()
    for quote in wanted:
        best: tuple[int, int] | None = None
        for first in range(len(spans)):
            for last in range(first, len(spans)):
                run = text[spans[first][0] : spans[last][1]]
                if prints_quote(run, quote) or (plain and _plain(quote) in _plain(run)):
                    if best is None or last - first < best[1] - best[0]:
                        best = (first, last)
                    break
        if best is not None:
            drop.update(range(best[0], best[1] + 1))
    if not drop or len(drop) == len(spans):
        return text
    kept = "".join(text[start:end] for index, (start, end) in enumerate(spans) if index not in drop)
    return kept.rstrip()


def without_quoted_rows(text: str, quotes: Collection[str]) -> str:
    """A kept table's printed form without the body rows that print a cited register row's quote
    (each row whitespace-squashed, as BC-18 matches). The header and its separator always stay.
    Unchanged when no row prints a quote, or when every body row does (that table is withheld,
    not kept)."""
    wanted = [_squash(quote) for quote in quotes if _squash(quote)]
    if not wanted:
        return text
    lines = text.split("\n")
    body = [
        index
        for index, line in enumerate(lines)
        if index >= 2 and line.strip().startswith("|")
    ]
    drop = {index for index in body if any(prints_quote(lines[index], quote) for quote in wanted)}
    # A quote that spans rows (Words .NET ``049.table``: a whole row and the start of the next)
    # withholds the rows its lines print in full; the row it only begins stays.
    for raw in quotes:
        parts = [flat_squash(part) for part in raw.split("\n") if part.strip()]
        if len(parts) < 2:
            continue
        for index in body:
            if flat_squash(lines[index]) == parts[0] and all(
                body_index in body and flat_squash(lines[body_index]).startswith(part)
                for body_index, part in zip(range(index + 1, index + len(parts)), parts[1:])
            ):
                drop.add(index)
    if not drop or set(body) <= drop:
        return text
    return "\n".join(line for index, line in enumerate(lines) if index not in drop)


_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


def _is_reference_sentence(quote: str) -> bool:
    """Whether ``quote`` is a sentence BC-07 reads as pointing at something the README does not have ("the
    examples above"), standing alone: the only quote a list item is trimmed by sentence for (BL-640). Every
    other quote (a register row, a flagged claim) withholds its item as before, so no sealed list moves."""
    from repo_presenter.readme.composition.references import dangling_references

    return bool(dangling_references(quote))


def without_quoted_items(text: str, quotes: Collection[str]) -> str:
    """A kept list's printed form without the items (a marker line, its continuation lines and
    its nested sub-items) that print a cited register row's quote: the innermost item that prints
    it, so a quote in a nested sub-item withholds that sub-item only (P2, 2026-11-14: Email C++'s
    two signature bullets sit under the single top-level item of ``053.list`` and
    ``059.003.list``). Unchanged when no item prints one, or when every item does (that list is
    withheld, not kept)."""
    wanted = [_squash(quote) for quote in quotes if _squash(quote)]
    if not wanted:
        return text
    # One block per item marker line, at any depth, with its continuation lines; a block's
    # subtree is the block and every deeper block right after it.
    blocks: list[tuple[int, list[str]]] = []
    lead: list[str] = []
    for line in text.split("\n"):
        if _LIST_ITEM.match(line):
            blocks.append((len(line) - len(line.lstrip(" \t")), [line]))
        elif blocks:
            blocks[-1][1].append(line)
        else:
            lead.append(line)
    if not blocks:
        return text

    def subtree_end(index: int) -> int:
        end = index + 1
        while end < len(blocks) and blocks[end][0] > blocks[index][0]:
            end += 1
        return end

    def joined(start: int, end: int) -> str:
        return "\n".join(line for _depth, lines in blocks[start:end] for line in lines)

    # Each quote withholds the innermost item that prints it whole: a nested sub-item when the
    # quote sits inside it (Email C++ ``053.list``/``059.003.list``: a signature bullet under the
    # one top-level type item, which withheld whole would withhold the whole list), else the
    # nearest enclosing item, as for a top-level item.
    dropped = [False] * len(blocks)
    cut = False
    ends = [subtree_end(index) for index in range(len(blocks))]
    for quote in wanted:
        holding = [prints_quote(joined(index, ends[index]), quote) for index in range(len(blocks))]
        for index in range(len(blocks)):
            if not holding[index] or any(holding[child] for child in range(index + 1, ends[index])):
                continue
            # BL-640 (R14): an item of several sentences whose OWN text holds the quote as sentences keeps the
            # others (TeX Python: "Plain TeX is the supported format. ... The examples above pass ..." loses
            # only the pointing sentence, not the statement of the supported format).
            own = "\n".join(blocks[index][1])
            if prints_quote(own, quote) and _is_reference_sentence(quote):
                trimmed = without_quoted_sentences(own, [quote])
                if trimmed != own and _LIST_ITEM.sub("", trimmed, count=1).strip() and not prints_quote(trimmed, quote):
                    blocks[index] = (blocks[index][0], trimmed.split("\n"))
                    cut = True
                    continue
            for member in range(index, ends[index]):
                dropped[member] = True
    if all(dropped) or not (any(dropped) or cut):
        return text
    kept = [line for (_depth, lines), drop in zip(blocks, dropped) if not drop for line in lines]
    return "\n".join([*lead, *kept])


def withheld_form(unit_id: str, text: str, quotes: Collection[str]) -> str:
    """The printed form of a kept unit whose disposition cites OPEN register rows with these
    quotes: a code block without the lines that print them, a paragraph without the sentences
    that do, a table without the rows and a list without the items that do. Any other kind is
    unchanged (it is corrected or withheld as a whole).

    Tables and lists (hosted Lane R runs 43473790998, 3D .NET ``050.table``, and 43473796319, 3D
    Python ``060.table`` / ``010.list``): the register confirmed single rows of the maintainers'
    type table false after the seal that restored it, so keeping the table printed them (BC-18) and
    superseding it lost its true rows' members (BC-05/BC-17) -- no disposition could pass."""
    if not quotes:
        return text
    if unit_id.endswith(".code_block"):
        return without_quoted_lines(text, quotes)
    if unit_id.endswith(".paragraph"):
        return without_quoted_sentences(text, quotes)
    if unit_id.endswith(".table"):
        return without_quoted_rows(text, quotes)
    if unit_id.endswith(".list"):
        return without_quoted_items(text, quotes)
    return text


def withheld_rows_form(unit_id: str, text: str, quotes: Collection[str]) -> str:
    """``withheld_form`` for the kinds ``surface_claims.kept_unit_form`` does not withhold itself
    (a table's rows, a list's items); every other kind is returned as given. The renderer
    (``placement``) and the reviewer's printed test apply it before ``kept_unit_form``."""
    if quotes and unit_id.endswith((".table", ".list")):
        return withheld_form(unit_id, text, quotes)
    return text


def omission_holds(unit_id: str, text: str, quotes: Collection[str]) -> bool:
    """Whether keeping the unit while citing these quotes stops it printing every one of them,
    with something of it still left to print."""
    printed = withheld_form(unit_id, text, quotes)
    return bool(quotes) and bool(_squash(printed)) and not any(
        prints_quote(printed, quote) for quote in quotes
    )


def withheld_text_holds(unit_id: str, text: str, quotes: Collection[str], item: str) -> bool:
    """Whether ``item`` (a command, an identifier, a block) is printed by the unit as written but
    not by its withheld form: the part of it the cited register rows confirm false."""
    wanted = _squash(item)
    if not wanted or wanted not in _squash(text):
        return False
    return wanted not in _squash(withheld_form(unit_id, text, quotes))


def line_omission_holds(text: str, quotes: Collection[str]) -> bool:
    """Whether keeping a code block with these cited quotes stops it printing every one of them."""
    return omission_holds(".code_block", text, quotes)


def _instruction(row: FindingRecord) -> str:
    truth = row.truth or "remove or correct the claim"
    return (
        f"The README text {row.quote!r} is false ({row.description}). Correct it: {truth}"
        + (f" (evidence: {row.evidence})" if row.evidence else "")
        + f". The confirmed register row is citable evidence: cite {row.citation_id()} in fact_ids"
    )


def _regression_instruction(row: FindingRecord) -> str:
    truth = row.truth or "remove or correct the claim"
    return (
        f"The README text {row.quote!r} was confirmed false ({row.description}) and corrected before"
        f"; it must never be printed again. Correct it: {truth}"
        + (f" (evidence: {row.evidence})" if row.evidence else "")
    )


def must_correct_failures(candidate: Candidate) -> list[Failure]:
    """One failure per place a register quote (an open row, or a resolved one printed again) is
    printed."""
    route = LANE_L if candidate.lane.upper() in ("L", "LANE_L") else LANE_R
    try:
        rows = regression_rows(
            candidate.entry.repository,
            route,
            candidate.findings_path if candidate.findings_path is not None else DEFAULT_FINDINGS_PATH,
        )
    except (OSError, ValueError, FindingsRegisterError):
        return []
    if not rows:
        return []
    readme = _squash(candidate.readme)
    printed = [row for row in rows if _squash(row.quote) in readme]
    if not printed:
        return []
    placed = [(p.unit_id, _squash(p.text)) for p in placements_of(candidate) if p.outcome == "placed"]
    sections = {name: _squash(text) for name, text in section_texts(candidate.readme).items()}
    failures: list[Failure] = []
    for row in printed:
        quote = _squash(row.quote)
        if row.status == STATUS_OPEN:
            instruction = _instruction(row)
            detail = f"open finding ({row.description}) still printed: {instruction}"
        else:
            instruction = _regression_instruction(row)
            detail = f"resolved finding ({row.description}) printed again: {instruction}"
        units = [unit for unit, text in placed if quote in text]
        if units:
            failures.extend(
                Failure("RECONCILING", detail, unit=unit, quote=row.quote, instruction=instruction)
                for unit in units
            )
            continue
        named = [name for name, text in sections.items() if quote in text]
        failures.extend(
            Failure("COMPOSING", detail, section=name, quote=row.quote, instruction=instruction)
            for name in (named or [None])
        )
    return failures


# --- BL-210: the correction BC-18 owes, applied before the seal ----------------------------------
#
# BC-18 only ever *judged*: a sentence an OPEN register row confirms false stayed printed until a
# model repair happened to drop it, and when the false text was the whole unit the repair refused
# (3D .NET ``scene.Save("output.obj", FileFormat.WavefrontOBJ);``, four hosted runs running).
# ``register_corrected`` is the deterministic, zero-call correction of the AUTHORED text: it
# withholds exactly what a row confirms false (a sentence, or a whole capability / API hub when
# nothing true is left of it) and returns an R14 record per change, citing the row. The inherited
# half is ``reconciliation.dispositions._fold_register_kept_units``; the plan's examples are
# ``corrected_plan_examples``. Measured on the 8 failing Lane R seals (``recertify --all``).

#: The rule id every record of this correction carries (R14).
REGISTER_CORRECTION_RULE = "BL-210"
#: A register quote or unit text shorter than this (plain, squashed) is never matched by containment.
_MIN_MATCH = 12


def _plain(text: str) -> str:
    return " ".join(text.replace("`", "").split())


#: The one authored clause the renderer prints after its own Enterprise Edition sentence (BL-350).
_ENTERPRISE_SLOT = ("enterprise_relationship", "context")
#: The rule of the recorded decision to withhold that clause when it carries the maintainers' own
#: paragraph about the commercial product (BL-480, R14, R42): the independent review found no fact
#: that supports what the paragraph says the other product adds, and the repository cannot verify a
#: statement about a different product.
ENTERPRISE_CLAIM_RULE = "BL-480"
#: The rationale written on each inherited unit that decision omits. "no longer" is the wording every
#: reader of an omission (BC-17's ``disposition_is_non_loss``) accepts as a recorded, evidenced one.
ENTERPRISE_CLAIM_RATIONALE = (
    f"Omitted by the {ENTERPRISE_CLAIM_RULE} last-resort degrade (R14, R42): the independent review "
    "found no fact that supports what this paragraph says the commercial product adds, and this "
    "repository cannot verify a statement about a different product, so it is no longer made; the "
    "verified Enterprise Edition link stays in the closing sentence of Scope and Limitations"
)
#: The renderer's own Enterprise sentence followed by more text: a quote that starts there is the
#: closing paragraph of Scope, and the only authored text in it is the Enterprise clause.
_ENTERPRISE_SHELL_LEAD = re.compile(r"Enterprise Edition\]\(https?://[^)\s]+\)\.\s+\S")


def _printed_text(unit: Mapping[str, Any]) -> str:
    """The text of an authored unit as the README prints it: the Enterprise clause is raised to the
    start of a sentence by the renderer (``it adds ...`` prints ``It adds ...``)."""
    text = str(unit.get("text", ""))
    if (str(unit.get("section", "")), str(unit.get("slot", ""))) == _ENTERPRISE_SLOT:
        from repo_presenter.readme.composition.renderer import _sentence_start

        return _sentence_start(text.strip())
    return text


def _correction_rows(repository: str, path: Path | None) -> list[FindingRecord]:
    try:
        rows = regression_rows(repository, LANE_R, path if path is not None else DEFAULT_FINDINGS_PATH)
    except (OSError, ValueError, FindingsRegisterError):
        return []
    return [row for row in rows if len(_plain(row.quote)) >= _MIN_MATCH]


def _record(
    slot: str, section: str, rows: Collection[Any], action: str, rule: str = REGISTER_CORRECTION_RULE
) -> dict[str, Any]:
    return {
        "rule": rule,
        "slot": slot,
        "section": section,
        "action": action,
        "findings": sorted({row.citation_id() for row in rows}),
    }


def register_corrected(
    plan: Mapping[str, Any],
    units: Mapping[str, Any],
    repository: str,
    path: Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """``(plan, units, records)`` with the authored text a register row confirms false withheld.

    * A unit whose text prints a row's quote loses the shortest run of sentences that prints it
      (``without_quoted_sentences``); every other sentence is kept as written.
    * A unit that is nothing but the false text (its text is the quote, or lies inside it) is
      dropped when its slot can stand without it: a capability leaves the plan and the later ones
      are renumbered; an API hub or type row falls back to the renderer's fact-true row (R43(4),
      recorded the way that fallback already is). The opening and the other prose slots are never
      dropped: they stay for BC-18 to judge.
    * Pure and idempotent; with no register rows, or nothing printing one, the inputs come back
      unchanged and ``records`` is empty. Each change is one R14 record naming the rule and the
      register rows (also appended to ``units["register_corrections"]``).
    """
    rows = _correction_rows(repository, path)
    new_plan, new_units, records, _status = _withhold_flagged(plan, units, rows)
    return new_plan, new_units, records


#: The rule id of the last-resort degrade (BL-240) and the list of its R14 records in the units.
DEGRADE_RULE = "BL-240"
DEGRADE_RECORDS_KEY = "degrade_records"


@dataclass(frozen=True)
class FlaggedText:
    """One piece of printed text a blocking check flags, shaped like the register row the
    withholding below reads (``quote`` and ``citation_id()``), so the BL-210 lever serves both."""

    quote: str
    label: str
    #: The quote is a paragraph the candidate prints twice (``duplicate_paragraph``, BL-320).
    duplicate: bool = False

    def citation_id(self) -> str:
        return self.label


_BARE_IDENTIFIER = re.compile(r"(?<![\w.`])[a-z][a-z0-9]*(?:[A-Z][a-z0-9]*)+(?![\w`])|(?<![\w.`])[a-z]+(?:_[a-z0-9]+)+(?![\w`])")
_CODE_SPAN = re.compile(r"`([^`\n]+)`")


def _identifier_clause(
    unit: Mapping[str, Any],
    text: str,
    kept: str,
    facts: Any,
    readme: str | None,
    rows: Sequence[Any],
) -> tuple[str, list[str]]:
    """BL-562: ``(clause, fact ids)`` naming the public symbols a withheld sentence of an authored unit carried
    that the maintainers' text it restates also carries and that nothing else the candidate prints holds, or
    ``("", [])`` when there are none (the plain withholding then stands).

    Hosted Lane R refresh, PSD Java run 44898282006: the API Reference introduction restated the maintainers'
    paragraph ("... returns editable per-layer metadata through its getLayers method"), the independent review
    found no fact that supports "editable", and withholding the sentence lost ``getLayers()`` (BC-17), the
    one place the candidate named it, so the degrade was discarded. The identifier is not the unsupported
    claim: the clause states only what the symbol facts state (a public class or enum, a public member of its
    owner), so nothing is invented and the unsupported statement stays withheld.

    A symbol qualifies when (a) it is a SUPPORTED public symbol the withheld text names (a code span, or a bare
    camelCase / snake_case word), (b) the maintainers' README prints it in a code span (what BC-17 counts as an
    API identifier of the published README, whichever unit carries it), and (c) neither the unit's kept text
    nor the rest of ``readme`` (the quoted text excised) prints it. With no ``readme`` only (a)-(b) and the
    kept text are tested, so the clause is never short of what BC-17 asks for."""
    spans = " ".join(
        span
        for fact in facts.by_kind("inherited_unit")
        if not fact.id.endswith(".code_block")
        for span in _CODE_SPAN.findall(fact.value)
    )
    removed_text = " ".join(str(getattr(r, "quote", "")) for r in rows)
    named = {m.strip().removesuffix("()") for m in _CODE_SPAN.findall(removed_text)} | set(
        _BARE_IDENTIFIER.findall(removed_text)
    )
    by_name: dict[str, list[Any]] = {}
    for fact in facts.by_kind("public_symbol"):
        if fact.polarity != "SUPPORTED":
            continue
        simple = re.split(r"\.|::", fact.value.removesuffix("()"))[-1]
        if simple in named or fact.value.removesuffix("()") in named:
            by_name.setdefault(simple, []).append(fact)
    # A name two public symbols share cannot be stated without choosing one: it stays with the plain withholding.
    symbols = {name: found[0] for name, found in by_name.items() if len(found) == 1}
    elsewhere = kept
    if readme is not None:
        wanted = [flat_squash(getattr(r, "quote", "")) for r in rows]
        lines = []
        for line in readme.splitlines():
            squashed = flat_squash(line)
            held = [w for w in wanted if w and w in squashed]
            if held:
                # the quoted text is excised: a line that is nothing else goes whole, a paragraph keeps
                # its other sentences
                line = "" if squashed in held else without_quoted_sentences(line, held)
            lines.append(line)
        elsewhere = "\n".join([*lines, kept])

    def prints(name: str, haystack: str) -> bool:
        return re.search(r"(?<![\w.])" + re.escape(name) + r"(?![\w])", haystack) is not None

    required = {
        name: fact
        for name, fact in symbols.items()
        if prints(name, spans) and not prints(name, elsewhere)
    }
    if not required:
        return "", []
    types = [(n, f) for n, f in required.items() if (f.attributes or {}).get("symbol_kind") in {"class", "enum"}]
    members = [(n, f) for n, f in required.items() if (n, f) not in types]
    parts = [f"the `{n}` {(f.attributes or {}).get('symbol_kind')}" for n, f in sorted(types)]
    for name, fact in sorted(members):
        owner = re.split(r"\.|::", fact.value.removesuffix("()"))[-2:-1]
        kind = "property" if (fact.attributes or {}).get("member_kind") == "property" else "method"
        parts.append(f"the `{name}` {kind}" + (f" of `{owner[0]}`" if owner else ""))
    listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + f" and {parts[-1]}"
    return f"The public API includes {listed}.", [f.id for f in required.values()]


def _withhold_flagged(
    plan: Mapping[str, Any],
    units: Mapping[str, Any],
    rows: Sequence[Any],
    *,
    rule: str = REGISTER_CORRECTION_RULE,
    guard_inherited: bool = False,
    facts: Any = None,
    readme: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], dict[int, str]]:
    """The one withholding both ``register_corrected`` (rows of the findings register, BL-210) and
    the last-resort degrade (``degrade_claims``, BL-240) apply: ``(plan, units, records, status)``.

    ``status`` maps each row's index to ``"handled"`` (a sentence withheld, or a slot that could
    stand without it dropped) or ``"refused"`` (an authored unit prints it but no slot lever
    applies: left for the check to judge). An index absent from it matched no authored unit.
    ``guard_inherited`` refuses to drop a whole unit that cites an inherited unit: that is a
    must-carry carrier and the degrade never touches it (R14).

    ``facts`` and ``readme`` (the degrade passes them, BL-562) let a withheld sentence that carries an
    identifier the maintainers' text it restates holds, and that nothing else prints, leave that identifier
    behind as a fact-true clause (``_identifier_clause``) instead of dropping it with the sentence (BC-17)."""
    import copy

    unit_list = [u for u in units.get("units", []) if isinstance(u, Mapping)]
    if not rows or not unit_list:
        return dict(plan), dict(units), [], {}
    status: dict[int, str] = {}
    key = "register_corrections" if rule == REGISTER_CORRECTION_RULE else DEGRADE_RECORDS_KEY
    new_plan = copy.deepcopy(dict(plan))
    new_units = copy.deepcopy(dict(units))
    records: list[dict[str, Any]] = []
    dropped_caps: list[int] = []
    omitted = list(new_units.get("omitted") or [])
    kept: list[dict[str, Any]] = []

    def index_of(matched: Sequence[Any]) -> list[int]:
        return [i for i, r in enumerate(rows) if any(r is m for m in matched)]

    def prints(row: Any, unit: Mapping[str, Any]) -> bool:
        plain = _plain(_printed_text(unit))
        quote = _plain(row.quote)
        return (len(quote) >= _MIN_MATCH and quote in plain) or (
            len(plain) >= _MIN_MATCH and plain in quote
        )

    # The degrade withholds a statement only from the one unit that owns it: text two units both
    # print is ambiguous, and the flag is left for the check to judge (BL-240).
    ambiguous = {
        i
        for i, row in enumerate(rows)
        if guard_inherited
        and not getattr(row, "duplicate", False)
        and sum(1 for u in new_units["units"] if prints(row, u)) > 1
    }
    # A paragraph printed twice is not ambiguous about WHICH unit owns it: every authored unit that prints it
    # is a copy. Two authored units printing the same paragraph left the degrade refusing the flag (BL-896,
    # hosted Words Java run 45337646762: "degrade: nothing kept (1 flag(s) tried)"). The first printing
    # authored unit stays when no copy is printed outside the authored units (a kept maintainers' unit, the
    # renderer), else every authored copy goes; each drop is an R14 record.
    first_copy: dict[int, int] = {}
    for i, row in enumerate(rows):
        if not (guard_inherited and getattr(row, "duplicate", False)):
            continue
        owners = [u for u in new_units["units"] if prints(row, u)]
        if len(owners) < 2:
            continue
        wanted = flat_squash(row.quote)
        outside = (
            readme is not None
            and len(wanted) >= _MIN_MATCH
            and flat_squash(readme).count(wanted) > len(owners)
        )
        if not outside:
            # ``owners`` walks ``new_units["units"]`` in the authoring stage's own generation
            # order, not the README's rendered position -- the renderer re-sorts by
            # ``section_order`` before printing (``renderer.without_repeated_paragraphs``).
            # BL-896 assumed the two coincide and kept whichever owner happened to come first in
            # that generation order. The opening is the one slot no lever below this point can
            # ever drop (no fallback text of its own, no capability/hub/type release, and
            # explicitly excluded from ``duplicate_unit_dropped``): when it is also an owner and
            # a different owner is kept instead, both copies survive and the finding never clears
            # (TC-033, R28 checked and ruled out -- the gap is this ordering, not a Java-port
            # variant; Words Java run 45987700340, still ``duplicate_paragraph`` on the same-hour
            # re-run after BL-896 merged). The opening stays whenever it owns the paragraph;
            # otherwise the first owner in generation order, as BL-896 had it.
            opening = next((u for u in owners if str(u.get("slot", "")) == "opening"), None)
            first_copy[i] = id(opening if opening is not None else owners[0])

    for unit in new_units["units"]:
        slot, section = str(unit.get("slot", "")), str(unit.get("section", ""))
        text = str(unit.get("text", ""))
        plain = _plain(_printed_text(unit))
        inside = [r for r in rows if len(_plain(r.quote)) >= _MIN_MATCH and _plain(r.quote) in plain]
        covering = [r for r in rows if len(plain) >= _MIN_MATCH and plain in _plain(r.quote)]
        if rule == DEGRADE_RULE and (section, slot) == _ENTERPRISE_SLOT and not inside and not covering:
            # The owner by position, not by text (BL-480): a quote that starts at the renderer's own
            # Enterprise sentence and runs on is that closing paragraph, whose only authored text is
            # this clause, whatever later edits did to the clause's characters.
            covering = [r for r in rows if _ENTERPRISE_SHELL_LEAD.search(_plain(r.quote))]
        if not inside and not covering:
            kept.append(unit)
            continue
        if any(first_copy.get(i) == id(unit) for i in index_of([*inside, *covering])):
            # the first copy of a paragraph several authored units print: it stays (BL-896)
            for i in index_of([*inside, *covering]):
                if first_copy.get(i) == id(unit):
                    status.setdefault(i, "handled")
            kept.append(unit)
            continue
        if ambiguous.intersection(index_of([*inside, *covering])):
            for i in index_of([*inside, *covering]):
                status.setdefault(i, "refused")
            kept.append(unit)
            continue
        # A quote that is the whole unit cannot be withheld sentence by sentence, but withholding the
        # sentences the other rows confirm false changes the unit, so it no longer prints it
        # (Cells C++ opening: one row quotes the whole paragraph, another its third sentence).
        partial = [r for r in inside if _plain(r.quote) != plain]
        if partial:
            corrected = without_quoted_sentences(text, [_plain(r.quote) for r in partial], plain=True).strip()
            if (
                corrected
                and corrected != text
                and not any(_plain(r.quote) in _plain(corrected) for r in rows)
            ):
                action = "sentence_withheld"
                if rule == DEGRADE_RULE and facts is not None:
                    clause, symbol_ids = _identifier_clause(unit, text, corrected, facts, readme, partial)
                    if clause:
                        corrected = f"{corrected} {clause}"
                        unit["fact_ids"] = list(dict.fromkeys([*(unit.get("fact_ids") or []), *symbol_ids]))
                        action = "sentence_rewritten"
                unit["text"] = corrected
                records.append(_record(slot, section, inside, action, rule))
                status.update({i: "handled" for i in index_of(inside)})
                kept.append(unit)
                continue
        involved = [*inside, *covering]
        # A paragraph printed twice, one copy being this whole authored prose unit: the other copy
        # still prints the text, so the authored copy is withheld, even when it cites the inherited
        # unit that carries the other copy (BL-320; the opening is never dropped).
        if (
            rule == DEGRADE_RULE
            and covering
            and all(getattr(r, "duplicate", False) for r in covering)
            and slot != "opening"
            and not slot.startswith(("capability:", "hub:", "type:"))
        ):
            records.append(_record(slot, section, covering, "duplicate_unit_dropped", rule))
            # BL-561: the dropped slot is then owed no unit (BC-04), as an API row's is after its fallback;
            # without the record every such drop added a failing BC-04 and the degrade discarded it
            # (hosted Cells C++ refresh run 44900529375: "adds failing check(s) ['BC-04']").
            from repo_presenter.readme.composition.authoring import DUPLICATE_UNIT_OMISSION_REASON

            omitted.append(
                {"fact_id": f"slot:{section}:{slot}", "slot": slot, "reason": DUPLICATE_UNIT_OMISSION_REASON,
                 "section": section}
            )
            # The inherited unit the dropped copy cited is carried by the copy that still prints (a must-carry
            # unit is cited or listed omitted with a reason, ``authoring.carried_unit_errors``).
            for cited_fact in unit.get("fact_ids") or []:
                if str(cited_fact).startswith("inherited_unit:"):
                    omitted.append(
                        {"fact_id": str(cited_fact), "reason": DUPLICATE_UNIT_OMISSION_REASON, "section": section}
                    )
            status.update({i: "handled" for i in index_of(covering)})
            continue
        cites_inherited = any(str(f).startswith("inherited_unit:") for f in unit.get("fact_ids") or [])
        if rule == DEGRADE_RULE and (section, slot) == _ENTERPRISE_SLOT:
            # BL-350: the closing sentence of Scope names the Enterprise Edition and links it from
            # the facts; only the "it adds ..." clause is authored. Without it the renderer prints
            # the fact-true sentence alone (its own fallback when no unit is authored).
            # BL-480: on every cell whose live README has an Enterprise paragraph the clause cites
            # that paragraph (the must-carry carrier), which BL-350's inherited guard refused, so the
            # lever never ran where it mattered. The clause is the maintainers' own text, so the
            # withholding is a recorded R14 decision (rule BL-480; ``degrade_claims`` rewrites the
            # paragraph's disposition), reached only when the independent review has faulted the
            # printed clause after every repair (the degrade is the last resort, R42).
            record = _record(slot, section, involved, "enterprise_context_withheld", rule)
            inherited = sorted(
                str(f) for f in unit.get("fact_ids") or [] if str(f).startswith("inherited_unit:")
            )
            if inherited:
                record["rule"] = ENTERPRISE_CLAIM_RULE
                record["inherited_units"] = inherited
            records.append(record)
            from repo_presenter.readme.composition.authoring import ENTERPRISE_CLAIM_OMISSION_REASON

            # The section's one slot is then owed no unit (BC-04), as an API row's is after its fallback.
            omitted.append(
                {
                    "fact_id": "link_target:product.enterprise",
                    "reason": ENTERPRISE_CLAIM_OMISSION_REASON,
                    "section": "enterprise_relationship",
                }
            )
            status.update({i: "handled" for i in index_of(involved)})
            continue
        if (
            guard_inherited
            and cites_inherited
            and facts is not None
            and slot != "opening"
            and not slot.startswith(("capability:", "hub:", "type:"))
        ):
            # BL-562: the carrier of a maintainers' paragraph whose whole text is flagged keeps the
            # identifiers that paragraph holds and nothing else prints, as one fact-true clause.
            clause, symbol_ids = _identifier_clause(unit, text, "", facts, readme, involved)
            if clause:
                unit["text"] = clause
                unit["fact_ids"] = list(dict.fromkeys([*(unit.get("fact_ids") or []), *symbol_ids]))
                records.append(_record(slot, section, involved, "unit_rewritten", rule))
                status.update({i: "handled" for i in index_of(involved)})
                kept.append(unit)
                continue
        if guard_inherited and cites_inherited:
            for i in index_of(involved):
                status.setdefault(i, "refused")
            kept.append(unit)
            continue
        if rule == DEGRADE_RULE and (section, slot) == ("api_reference", "intro"):
            # BL-581: the API Reference's authored intro has no renderer fallback of its own, so a whole-text
            # flag was left for the checks and the candidate ended REJECT (hosted PSD Java 44920305486: "The
            # `PsdImage` class serves as the main entry point ..."). The renderer prints the verified type
            # count and the Core API table without it: the slot is released on the record (R14), as an API
            # row's is after its fallback. Reached only for a unit that cites no inherited unit (above).
            from repo_presenter.readme.composition.authoring import INTRO_CLAIM_OMISSION_REASON

            omitted.append(
                {"fact_id": f"slot:{section}:{slot}", "slot": slot, "reason": INTRO_CLAIM_OMISSION_REASON,
                 "section": section}
            )
            records.append(_record(slot, section, involved, "intro_withheld", rule))
            status.update({i: "handled" for i in index_of(involved)})
            continue
        if slot.startswith("capability:") and slot.split(":", 1)[1].isdigit():
            dropped_caps.append(int(slot.split(":", 1)[1]))
            records.append(_record(slot, section, involved, "capability_dropped", rule))
            status.update({i: "handled" for i in index_of(involved)})
            continue
        if slot.startswith(("hub:", "type:")):
            from repo_presenter.readme.composition.authoring import API_ROW_FALLBACK_REASON

            omitted.append(
                {
                    "fact_id": slot.split(":", 1)[1],
                    "reason": API_ROW_FALLBACK_REASON
                    + f"; withheld by {rule}: "
                    + (
                        "the findings register confirms its text false"
                        if rule == REGISTER_CORRECTION_RULE
                        else "a blocking check flags its text"
                    ),
                    "section": section,
                }
            )
            records.append(_record(slot, section, involved, "api_row_fallback", rule))
            status.update({i: "handled" for i in index_of(involved)})
            continue
        for i in index_of(involved):
            status.setdefault(i, "refused")
        kept.append(unit)
    if dropped_caps:
        gone = sorted(set(dropped_caps))
        caps = new_plan.get("core_capabilities", [])
        new_plan["core_capabilities"] = [c for i, c in enumerate(caps, start=1) if i not in gone]
        renumbered: list[dict[str, Any]] = []
        for unit in kept:
            slot = str(unit.get("slot", ""))
            if slot.startswith("capability:") and slot.split(":", 1)[1].isdigit():
                index = int(slot.split(":", 1)[1])
                unit["slot"] = f"capability:{index - sum(1 for g in gone if g < index)}"
            renumbered.append(unit)
        kept = renumbered
    new_units["units"] = kept
    if omitted != list(new_units.get("omitted") or []):
        new_units["omitted"] = omitted
    if records:
        new_units[key] = [*new_units.get(key, []), *records]
    return new_plan, new_units, records, status


def corrected_plan_examples(
    plan: Mapping[str, Any], units: Mapping[str, Any], facts: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(plan, units)`` without the planned examples whose code prints a line a register row
    confirms false (``planning.register_refuted_example_ids``; a fresh plan can no longer select
    them, a sealed plan still may - BL-210).

    A refuted additional example leaves ``additional_example_ids`` with its ``workflow:`` unit. A
    refuted Quick Start example is replaced by the next example that is not refuted: the second
    Quick Start one, else an additional one. The replacement brings the text already authored
    about it (``lead_in:2`` / its ``workflow:`` unit) as the slot's lead-in, so the lead-in always
    describes the code printed under it; a refuted second Quick Start example with nothing to
    replace it is dropped with its lead-in. A refuted first one with nothing to replace it stays
    (the section must print code), for BC-18 to judge. One R14 record per change."""
    from repo_presenter.readme.composition.planning import register_refuted_example_ids

    refuted = register_refuted_example_ids(facts)
    first = plan.get("quick_start_example_id")
    second = plan.get("second_quick_start_example_id")
    additional = list(plan.get("additional_example_ids", []))
    if not refuted or not (first in refuted or second in refuted or any(i in refuted for i in additional)):
        return dict(plan), dict(units)
    new_plan = dict(plan)
    new_units = dict(units)
    all_units = [dict(u) for u in units.get("units", []) if isinstance(u, Mapping)]
    records: list[dict[str, Any]] = []

    def unit_of(slot: str) -> dict[str, Any] | None:
        return next((u for u in all_units if u.get("slot") == slot), None)

    def drop(slot: str) -> None:
        all_units[:] = [u for u in all_units if u.get("slot") != slot]

    def note(slot: str, example_id: str, action: str, replacement: str = "") -> None:
        records.append(
            {"rule": REGISTER_CORRECTION_RULE, "slot": slot, "section": "examples",
             "action": action, "example": example_id, "replacement": replacement, "findings": []}
        )

    pool: list[tuple[str, str]] = []  # (example id, slot of the unit that introduces it)
    if second and second not in refuted:
        pool.append((str(second), "lead_in:2"))
    for example_id in additional:
        if example_id not in refuted and example_id not in (first, second):
            pool.append((str(example_id), f"workflow:{example_id}"))

    def replace(slot: str, old: Any) -> bool:
        if not pool:
            return False
        example_id, source_slot = pool.pop(0)
        source = unit_of(source_slot)
        target = unit_of(slot)
        if source is None or target is None:
            return False
        target["text"] = source.get("text", "")
        target["fact_ids"] = list(dict.fromkeys([example_id, *source.get("fact_ids", [])]))
        key = "quick_start_example_id" if slot == "lead_in" else "second_quick_start_example_id"
        new_plan[key] = example_id
        if source_slot == "lead_in:2":
            new_plan["second_quick_start_example_id"] = None
        else:
            new_plan["additional_example_ids"] = [
                i for i in new_plan.get("additional_example_ids", []) if i != example_id
            ]
        drop(source_slot)
        note(key, str(old), "example_replaced", example_id)
        return True

    if first in refuted:
        replace("lead_in", first)
    if second in refuted:
        if not replace("lead_in:2", second):
            new_plan["second_quick_start_example_id"] = None
            drop("lead_in:2")
            note("second_quick_start_example_id", str(second), "example_withheld")
    for example_id in [i for i in new_plan.get("additional_example_ids", []) if i in refuted]:
        new_plan["additional_example_ids"] = [
            i for i in new_plan["additional_example_ids"] if i != example_id
        ]
        drop(f"workflow:{example_id}")
        if new_plan.get("flagship_example_id") == example_id:
            new_plan["flagship_example_id"] = None
        note(f"workflow:{example_id}", str(example_id), "example_withheld")
    new_units["units"] = all_units
    new_units["register_corrections"] = [*new_units.get("register_corrections", []), *records]
    return new_plan, new_units


def withheld_printed_text(
    readme: str, repository: str, path: Path | None = None, degraded: Sequence[str] = ()
) -> str:
    """The rendered README without the lines and sentences an OPEN register row confirms false that
    reach it from no unit this module can correct: text the renderer derives from facts (the
    Dependencies sentence, an API table row), the last stop of BL-210's correction.

    Outside code fences and tables only. A line that is the whole quote is dropped; otherwise the shortest run of sentences holding it
    is withheld from its line. Anything a quote still matches afterwards stays for BC-18 to judge,
    and a README no row is printed in is returned unchanged (so a passing seal never changes).

    ``degraded`` are the quotes the last-resort degrade recorded in the units
    (``units["degraded_quotes"]``, BL-240): printed text no authored unit or inherited unit owns,
    withheld the same way and only when it is still printed."""
    rows = [
        *_correction_rows(repository, path),
        *(FlaggedText(q, DEGRADE_RULE) for q in degraded if len(_plain(q)) >= _MIN_MATCH),
    ]
    if not rows:
        return readme
    flat = flat_squash(readme)
    quotes = [q for q in (flat_squash(r.quote) for r in rows) if q in flat]
    if not quotes:
        return readme
    lines = readme.split("\n")
    drop: set[int] = set()
    inside = False
    for index, line in enumerate(lines):
        if line.strip().startswith(("```", "~~~")):
            inside = not inside
            continue
        if inside or not line.strip():
            continue
        plain = flat_squash(line)
        for raw in rows:
            parts = [flat_squash(p) for p in raw.quote.split("\n") if p.strip()]
            for part in parts:
                if not part or len(part) < _MIN_MATCH:
                    continue
                if line.lstrip().startswith("|"):
                    continue  # a table row is a unit's or the API table's: never dropped here
                elif plain == part:
                    drop.add(index)
                elif part in plain and len(parts) == 1:
                    kept = without_quoted_sentences(line, [part])
                    if kept != line and part not in flat_squash(kept):
                        lines[index] = kept
    # A heading whose whole body was withheld goes with it (nothing is left under it to print).
    for index, line in enumerate(lines):
        if not line.startswith("#") or index in drop:
            continue
        body = []
        for follow in range(index + 1, len(lines)):
            if lines[follow].startswith("#"):
                break
            body.append(follow)
        if any(i in drop for i in body) and all(i in drop or not lines[i].strip() for i in body):
            drop.add(index)
    kept_lines = [line for index, line in enumerate(lines) if index not in drop]
    return "\n".join(kept_lines)


def corrected_authored(
    plan: Mapping[str, Any],
    units: Mapping[str, Any],
    document: Any,
    investigation: Mapping[str, Any] | None = None,
    dispositions: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The plan and authored units with what an OPEN findings-register row confirms false
    withheld (BL-210; ``must_correct.register_corrected`` and ``corrected_plan_examples``), and
    each unit's citations narrowed to what its section may still cite once a capability or example
    left the plan (BC-04). Pure; zero calls; unchanged when no row is printed."""
    from repo_presenter.readme.composition.authoring import section_selections

    new_plan, new_units, _records = register_corrected(plan, units, document.repository)
    new_plan, new_units = corrected_plan_examples(new_plan, new_units, document)
    if new_plan == dict(plan) and new_units == dict(units):
        return dict(plan), dict(units)
    investigation = dict(investigation or {})
    dispositions = dict(dispositions or {})

    def allowed(section: str, which: Mapping[str, Any]) -> frozenset[str]:
        return frozenset(section_selections(section, dict(which), investigation, dispositions, document)[0])

    cache: dict[str, frozenset[str]] = {}
    for unit in new_units.get("units", []):
        section = str(unit.get("section", ""))
        if section not in cache:
            cache[section] = allowed(section, plan) - allowed(section, new_plan)
        gone = cache[section]
        if gone and any(fid in gone for fid in unit.get("fact_ids", [])):
            unit["fact_ids"] = [fid for fid in unit["fact_ids"] if fid not in gone]
    return dict(new_plan), dict(new_units)


# --- BL-240: the last-resort degrade, reached only after repair has failed ------------------------
#
# Hosted Lane R (2026-11-18, cohort on c4df998) still ended in REJECT or an unrepairable defect on
# ONE authored sentence, row or inherited unit a check flags as contradicting the facts: BC-14 /
# claim_contradiction ``Euler`` named a property of ``Transform``, ``Scene.clear`` called a property,
# a ``.fbx`` input claim reachable only through a stub; the model's repair refused or returned the
# same text twice. The candidate then failed whole for one sentence. ``degrade_claims`` applies the
# deterministic lever the system already has for each origin, with an R14 record naming this rule:
#   * an authored unit loses the flagged sentence (a capability or API row that is only that text
#     leaves the plan / falls back to the fact-true row: BL-210's ``_withhold_flagged``);
#   * an inherited unit kept as written is omitted, citing the fact the flag names (never a unit an
#     authored unit cites: that is a must-carry carrier);
#   * text no unit owns (a row the renderer derives from a docstring) is recorded in
#     ``units["degraded_quotes"]`` and the renderer prints its fact-true row / drops the sentence.
# The caller (``cascade._degrade_settled``) re-judges the result and keeps it only when no blocking
# check is newly failed and the blocking load strictly falls, so a passing README never changes.

DEGRADED_QUOTES_KEY = "degraded_quotes"
#: The rationale of an inherited unit the degrade omits; "contradict" is what every reader of an
#: omission (BC-17's ``disposition_is_non_loss``) accepts as the evidenced, recorded decision.
DEGRADED_OMISSION_RATIONALE = (
    f"Omitted by the {DEGRADE_RULE} last-resort degrade (R14): a blocking check shows it contradicts the facts: "
)
_FACT_ID = re.compile(r"\b[a-z_]+:[A-Za-z0-9_.\-/:]+[A-Za-z0-9_]")
#: The claim kinds of an LLM finding that say the printed text is false.
_FALSE_CLAIM_KINDS = frozenset({"contradiction", "unsupported_claim"})


@dataclass(frozen=True)
class ClaimFlag:
    """One printed statement a blocking check says the facts contradict: the narrowest text that
    holds it, why, and the inherited unit that carries it verbatim when the README keeps one."""

    quote: str
    detail: str
    check: str
    unit: str | None = None


def claim_flags(readme: str, facts: Any) -> list[ClaimFlag]:
    """Every statement BC-14 / ``claim_contradiction`` flags in ``readme``, narrowed to the single
    sentence that makes the claim when the flagged line holds several and the sentence alone
    reproduces the finding (the rules are sentence-local); otherwise the whole flagged line.
    Findings whose defect is a fact's (``EXTRACTING``) are not prose to withhold and are skipped."""
    from repo_presenter.readme.validation.claims import claim_findings

    lines = readme.splitlines()
    flags: list[ClaimFlag] = []
    for finding in claim_findings(readme, facts):
        if finding.stage == "EXTRACTING" or not 0 <= finding.line < len(lines):
            continue
        last = finding.last if finding.last is not None else finding.line
        text = "\n".join(lines[finding.line : last + 1]).strip()
        quotes = [text]
        if not text.lstrip().startswith(("|", "```", "~~~")):
            sentences = [s.strip() for s in _SENTENCE_END.split(text) if s.strip()]
            if len(sentences) > 1:
                alone = [
                    s
                    for s in sentences
                    if any(f.detail == finding.detail for f in claim_findings(s, facts))
                ]
                if alone:
                    quotes = alone
        flags.extend(ClaimFlag(q, finding.detail, "BC-14", finding.unit) for q in quotes if q)
    return list(dict.fromkeys(flags))


def verdict_flags(findings: Iterable[Any]) -> list[ClaimFlag]:
    """The quoted text of each blocking MODEL reviewer finding that says a printed statement is
    false (a deterministic rule's finding is ``claim_flags``' own, with its unit and sentence)."""
    flags = []
    for finding in findings:
        quote = str(getattr(finding, "quote", "") or "").strip()
        if (
            getattr(finding, "source", "") == "llm"
            and getattr(finding, "claim_kind", "") in _FALSE_CLAIM_KINDS
            and len(_plain(quote)) >= _MIN_MATCH
        ):
            flags.append(
                ClaimFlag(quote, str(getattr(finding, "message", "") or ""), str(finding.rule))
            )
    return list(dict.fromkeys(flags))


def duplicate_flags(findings: Iterable[Any]) -> list[ClaimFlag]:
    """The paragraph each blocking ``duplicate_paragraph`` finding says the candidate prints twice
    (BL-320); ``degrade_claims`` withholds the authored copy, never an inherited one."""
    flags = []
    for finding in findings:
        quote = str(getattr(finding, "quote", "") or "").strip()
        if getattr(finding, "rule", "") == "duplicate_paragraph" and len(_plain(quote)) >= _MIN_MATCH:
            flags.append(
                ClaimFlag(quote, str(getattr(finding, "message", "") or ""), "duplicate_paragraph")
            )
    return list(dict.fromkeys(flags))


def duplicate_opening_flags(findings: Iterable[Any]) -> list[ClaimFlag]:
    """The authored opening each blocking ``duplicate_opening_paragraph`` finding says only restates the
    inherited paragraph printed beside it. The remedy is the one BL-220 applies inside authoring
    (``authoring_retry.recover_restated_opening``) and BL-350 applies to a flagged opening: the unit becomes
    the format-facts sentence (``_opening_fact_true``); the inherited paragraph is kept as it was (R14).
    It is a separate class from ``duplicate_paragraph`` because that one withholds the authored copy
    outright, and an opening is never dropped. Reached after authoring when a zero-call restore returned the
    inherited paragraph to its own section AFTER the opening was authored (hosted OCR .NET 44775277577: the
    restore kept the paragraph the opening had only paraphrased, so the final review rejected the pair)."""
    flags = []
    for finding in findings:
        quote = str(getattr(finding, "quote", "") or "").strip()
        if getattr(finding, "rule", "") == "duplicate_opening_paragraph" and len(_plain(quote)) >= _MIN_MATCH:
            flags.append(
                ClaimFlag(quote, str(getattr(finding, "message", "") or ""), "duplicate_opening_paragraph")
            )
    return list(dict.fromkeys(flags))


def _inherited_holding(flag: ClaimFlag, dispositions: Mapping[str, Any], facts: Any) -> str | None:
    """The one inherited unit kept as written whose text prints the flag's quote, if exactly one."""
    from repo_presenter.readme.composition.placement import PLACED

    wanted = flat_squash(flag.quote)
    kept = {
        str(row.get("unit_id"))
        for row in dispositions.get("dispositions", [])
        if row.get("disposition") in PLACED
    }
    holding = [
        fact.id
        for fact in facts.by_kind("inherited_unit")
        if fact.id in kept and len(wanted) >= _MIN_MATCH and wanted in flat_squash(fact.value)
    ]
    return holding[0] if len(holding) == 1 else None


def _cited_facts(detail: str, facts: Any) -> list[str]:
    """The fact ids the flag's detail names, else the product's own identity: an omission must cite
    a fact to be an accounted one (``independent_reviewer._accounting_units``)."""
    known = {fact.id for fact in facts.facts}
    named = [m for m in dict.fromkeys(_FACT_ID.findall(detail)) if m in known]
    if named:
        return named[:3]
    return [fid for fid in ("package:name", "identity:repository") if fid in known][:1]


def _opening_fact_true(
    units: dict[str, Any], flags: Sequence[ClaimFlag], status: Mapping[int, str], facts: Any,
    dispositions: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """BL-350: an authored opening whose whole text is the flagged statement (the quote covers every
    sentence, so none can be withheld alone) becomes the one sentence the format facts state about
    the product, the words the renderer's own scope statement and BL-220's terminal-safe floor print
    (``authoring_retry._fact_true_opening_unit``); nothing is invented. Only an opening that cites no
    inherited unit and that exactly one flag owns; the facts must state a format, else it stays for
    the checks to judge. BL-580: a ``duplicate_opening_paragraph`` flag whose opening has no fact-true
    sentence of its own to give (no format fact, a cited inherited unit, or a sentence the maintainers'
    paragraph states too) releases the opening slot for that paragraph on the record when the opening adds
    nothing it lacks. Mutates ``units`` (a copy the caller owns); returns the R14 records."""
    from repo_presenter.readme.composition.authoring import (
        OPENING_RESTATED_OMISSION_REASON,
        opening_adds_nothing,
        opening_releasable,
    )
    from repo_presenter.readme.composition.authoring_retry import _fact_true_opening_unit
    from repo_presenter.readme.composition.components.identity import product_name_of_repository

    records: list[dict[str, Any]] = []
    all_units = units.get("units") or []
    for index, flag in enumerate(flags):
        if status.get(index) != "refused":
            continue
        owners = [
            u for u in all_units if isinstance(u, Mapping) and _prints(flag.quote, _printed_text(u))
        ]
        if len(owners) != 1 or (str(owners[0].get("section")), str(owners[0].get("slot"))) != (
            "opening", "opening"
        ):
            continue
        unit = owners[0]
        restated = flag.check == "duplicate_opening_paragraph" and dispositions is not None
        replaced = None
        if not any(str(f).startswith("inherited_unit:") for f in unit.get("fact_ids") or []):
            replaced = _fact_true_opening_unit(
                dict(unit), facts=facts, name=product_name_of_repository(facts.repository)
            )
        if replaced is not None and (
            replaced["text"] == unit.get("text")
            or (restated and opening_adds_nothing(replaced["text"], dispositions=dispositions, facts=facts))
        ):
            replaced = None
        if replaced is None:
            # BL-580: no fact-true sentence (the facts state no format, the opening cites the paragraph it
            # restates, or the format sentence is stated by that paragraph too: hosted HTML Python
            # 44916810423): the authored opening is released for the maintainers' paragraph, on the record,
            # when it adds nothing that paragraph lacks (R14). Any other flag leaves it for the checks.
            if restated and opening_releasable(unit, dispositions=dispositions, facts=facts):
                known = {fact.id for fact in facts.facts}
                ids = [
                    str(f) for f in unit.get("fact_ids") or []
                    if str(f).startswith("inherited_unit:") and str(f) in known
                ] or [fid for fid in ("package:name", "identity:repository") if fid in known][:1]
                if ids:
                    all_units = units["units"] = [u for u in all_units if u is not unit]
                    units["omitted"] = [
                        *(units.get("omitted") or []),
                        *(
                            {"fact_id": fid, "reason": OPENING_RESTATED_OMISSION_REASON,
                             "section": "opening", "slot": "opening"}
                            for fid in ids
                        ),
                    ]
                    records.append(
                        {
                            "rule": "BL-580", "slot": "opening", "section": "opening",
                            "action": "opening_released", "findings": [flag.check], "detail": flag.detail,
                        }
                    )
            continue
        unit.update(text=replaced["text"], fact_ids=replaced["fact_ids"])
        records.append(
            {
                "rule": DEGRADE_RULE, "slot": "opening", "section": "opening",
                "action": "opening_fact_true", "findings": [flag.check], "detail": flag.detail,
            }
        )
    return records


def _prints(quote: str, text: str) -> bool:
    """Whether ``quote`` and a unit's printed ``text`` hold one another (plain, squashed)."""
    a, b = _plain(quote), _plain(text)
    return (len(a) >= _MIN_MATCH and a in b) or (len(b) >= _MIN_MATCH and b in a)


def _omit_enterprise_paragraphs(
    records: Sequence[Mapping[str, Any]], by_unit: Mapping[str, dict[str, Any]], facts: Any
) -> list[dict[str, Any]]:
    """BL-480: the maintainers' Enterprise paragraph whose clause the degrade just withheld is
    omitted on the record, not left as "superseded by the renderer's sentence" (that sentence no
    longer carries what it said). Each inherited unit the withheld clause cited and that the plan
    placed for the closing sentence gets OMIT_UNSUPPORTED, citing the verified Enterprise target,
    with ``ENTERPRISE_CLAIM_RATIONALE``; an R14 record names it. Mutates ``by_unit``'s rows."""
    from repo_presenter.readme.composition.planning import ENTERPRISE_FACT_ID

    known = {fact.id for fact in facts.facts}
    out: list[dict[str, Any]] = []
    for record in records:
        if record.get("action") != "enterprise_context_withheld":
            continue
        for unit_id in record.get("inherited_units") or []:
            entry = by_unit.get(str(unit_id))
            if entry is None or entry.get("destination_section") != "enterprise_relationship":
                continue
            entry["disposition"] = "OMIT_UNSUPPORTED"
            entry["destination_section"] = None
            entry["fact_ids"] = (
                [ENTERPRISE_FACT_ID] if ENTERPRISE_FACT_ID in known else _cited_facts("", facts)
            )
            entry["rationale"] = ENTERPRISE_CLAIM_RATIONALE
            out.append(
                {
                    "rule": ENTERPRISE_CLAIM_RULE, "slot": str(unit_id),
                    "section": "enterprise_relationship", "action": "inherited_unit_omitted",
                    "findings": list(record.get("findings") or []),
                    "detail": "the clause printed from this paragraph is withheld with the Enterprise clause",
                }
            )
    return out


#: The rule of the recorded decision to withhold one row, item or sentence of a kept maintainers' unit that
#: a blocking check flags as unsupported, keeping the rest of the unit (BL-562, R14).
INHERITED_TEXT_RULE = "BL-562"


def _withhold_inherited_text(
    entry: dict[str, Any], unit_id: str, flag: ClaimFlag, facts: Any
) -> bool:
    """BL-562: record on the kept unit's disposition that the flagged row (a table), item (a list) or sentence
    (a paragraph) is withheld, and report whether that applies: only when the flag is a part of the unit and
    withholding it leaves something of the unit to print (``omission_holds``). A flag that is the whole unit
    is not this lever's (the unit is omitted whole, as before). The unit stays kept, so every other row it
    prints, every identifier it carries and its must-carry citations are untouched; BC-17 reads the record
    through ``withheld_quotes`` and accounts only for the text withheld. Mutates ``entry`` only when it applies."""
    unit = next((f for f in facts.by_kind("inherited_unit") if f.id == unit_id), None)
    if unit is None:
        return False
    quote = flag.quote.strip()
    recorded = [str(q) for q in entry.get(DEGRADE_WITHHELD_KEY) or ()]
    if quote in recorded or not omission_holds(unit_id, unit.value, [*recorded, quote]):
        return False
    entry[DEGRADE_WITHHELD_KEY] = [*recorded, quote]
    return True


def degrade_claims(
    plan: Mapping[str, Any],
    units: Mapping[str, Any],
    dispositions: Mapping[str, Any],
    flags: Sequence[ClaimFlag],
    facts: Any,
    readme: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """``(plan, units, dispositions, records)`` with each flagged statement withheld at its origin
    (see the BL-240 note above). Pure; zero calls; the inputs come back unchanged, with no
    records, when nothing is flagged or nothing applies. A statement whose only owner is a unit
    that cannot be withheld (an opening, an inherited unit an authored unit cites) is left printed
    for the checks to judge."""
    import copy

    if not flags:
        return dict(plan), dict(units), dict(dispositions), []
    rows = [FlaggedText(flag.quote, flag.check, flag.check == "duplicate_paragraph") for flag in flags]
    new_plan, new_units, records, status = _withhold_flagged(
        plan, units, rows, rule=DEGRADE_RULE, guard_inherited=True, facts=facts, readme=readme
    )
    # A duplicate_paragraph flag (BL-320) never rewrites the opening (BL-350's fact-true opening is for a
    # model-judged claim, not for a repeated paragraph).
    records.extend(
        _opening_fact_true(
            new_units, [flag for flag in flags if flag.check != "duplicate_paragraph"], status, facts, dispositions
        )
    )
    new_disp = copy.deepcopy(dict(dispositions))
    by_unit = {str(row.get("unit_id")): row for row in new_disp.get("dispositions", [])}
    records.extend(_omit_enterprise_paragraphs(records, by_unit, facts))
    cited = {
        str(fid)
        for unit in new_units.get("units", [])
        if isinstance(unit, Mapping)
        for fid in unit.get("fact_ids") or []
    }
    quotes: list[str] = []
    for index, flag in enumerate(flags):
        if index in status:
            continue
        if flag.check in ("duplicate_paragraph", "duplicate_opening_paragraph"):
            # No authored copy to withhold: the inherited copy is live content (R14), never dropped.
            continue
        unit_id = flag.unit or _inherited_holding(flag, new_disp, facts)
        if unit_id is not None:
            entry = by_unit.get(unit_id)
            from repo_presenter.readme.composition.placement import PLACED

            if (
                entry is None
                or entry.get("disposition") not in PLACED
                or unit_id.endswith((".heading", ".badge_row", ".html_block"))
            ):
                continue
            section = str(entry.get("destination_section") or "")
            if _withhold_inherited_text(entry, unit_id, flag, facts):
                records.append(
                    {
                        "rule": INHERITED_TEXT_RULE, "slot": unit_id, "section": section,
                        "action": "inherited_text_withheld", "findings": [flag.check],
                        "detail": flag.detail,
                    }
                )
                continue
            if unit_id in cited:
                continue  # an authored unit cites it: a must-carry carrier is never omitted whole
            entry["disposition"] = "OMIT_UNSUPPORTED"
            entry["destination_section"] = None
            entry["fact_ids"] = _cited_facts(flag.detail, facts)
            entry["rationale"] = (DEGRADED_OMISSION_RATIONALE + flag.detail)[:160]
            records.append(
                {
                    "rule": DEGRADE_RULE, "slot": unit_id, "section": section,
                    "action": "inherited_unit_omitted", "findings": [flag.check],
                    "detail": flag.detail,
                }
            )
            continue
        if flag.quote not in quotes:
            quotes.append(flag.quote)
            records.append(
                {
                    "rule": DEGRADE_RULE, "slot": "printed_text", "section": "",
                    "action": "printed_text_withheld", "findings": [flag.check],
                    "detail": flag.detail,
                }
            )
    if quotes:
        new_units[DEGRADED_QUOTES_KEY] = [*new_units.get(DEGRADED_QUOTES_KEY, []), *quotes]
    # ``_withhold_flagged`` filed its own records under the units; this driver's own ride with them.
    own = [
        r for r in records
        if r.get("action")
        in {"inherited_unit_omitted", "inherited_text_withheld", "printed_text_withheld", "opening_fact_true", "opening_released"}
    ]
    if own:
        new_units[DEGRADE_RECORDS_KEY] = [*new_units.get(DEGRADE_RECORDS_KEY, []), *own]
    if not records:
        return dict(plan), dict(units), dict(dispositions), []
    return new_plan, new_units, new_disp, records
