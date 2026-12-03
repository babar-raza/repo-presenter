"""Static format declarations of a PHP product, read from its source, never required or run.

New engineering - the old repository-presenter project never had a PHP plugin to build this for.
Designed against the same idiom ``go_format_declarations.py`` reads for Go, which PHP's own
camelCase method-naming convention matches far more closely than Java's constructor-vs-dispatch
split, .NET's declared-class-vs-switch split, or C++'s qualified-enum split: PHP ports of the same
product family name a method after the format it moves, in two shapes.

1. A **named-verb method** whose identifier itself states the format: ``exportToCsv``,
   ``importFromXlsx`` - the format name is the capitalised suffix of the PHP identifier, and the
   verb (``exportTo``/``saveAs`` for output, ``importFrom``/``loadFrom`` for input) says which
   direction.
2. The class's **bare ``save``/``load``** (or ``open``), which carries no format name in its own
   identifier at all - PHPDoc immediately above the method is the only place the real source
   states it (``/** Saves the workbook as a .xlsx file. */``), so this reader reads the extension
   out of that doc comment, exactly as the Go reader reads it out of a ``//`` doc comment.

Stated honestly: like Go's reader, this one has no second, independent signal to corroborate a
declaration against - a PHP method's mere existence already implies the file parses, and the
identifier (or its PHPDoc) is the only format statement there is. Both a "declaration" and a
"registration" record are emitted from the same single reading for this reason.
"""

from __future__ import annotations

import re
from pathlib import Path

from repo_presenter.core.examples import FormatDeclaration

_SOURCE_SUFFIX = ".php"
_MAX_FILE_BYTES = 2_000_000
_IGNORED_DIRECTORIES = frozenset({"vendor", ".git", "node_modules", "build", "dist", "cache"})
_NOT_THE_PRODUCT = frozenset(
    {"samples", "sample", "examples", "example", "demo", "demos", "tests", "test", "benchmarks"}
)

# `public function exportToCsv(...)` / `function importFromXlsx(...)` - the format name is the
# capitalised suffix of the identifier itself.
_NAMED_METHOD = re.compile(
    r"(?m)^[ \t]*(?:(?:public|private|protected|static|final|abstract)\s+)*"
    r"function\s+(exportTo|saveAs|importFrom|loadFrom)([A-Z]\w*)\s*\(",
)
_OUTPUT_VERBS = frozenset({"exportTo", "saveAs"})

# A class's bare `save(...)` / `load(...)` / `open(...)` - exact identifier match only (not a
# prefix), so this never matches `saveInternal`/`loadHelper`, which carry no format statement of
# their own.
_BARE_METHOD = re.compile(
    r"(?m)^[ \t]*(?:(?:public|private|protected|static|final|abstract)\s+)*"
    r"function\s+(save|load|open)\s*\(",
)
_OUTPUT_BARE = frozenset({"save"})

# An extension-looking token inside a doc comment: `.xlsx` in "Saves the workbook as a .xlsx
# file."
_DOC_EXTENSION = re.compile(r"\.([a-z]{2,5})\b", re.IGNORECASE)
_DOC_COMMENT_LINE = re.compile(r"^[ \t]*(?:/\*\*|\*/?)[ \t]?")


def _read(path: Path) -> str | None:
    try:
        if path.stat().st_size > _MAX_FILE_BYTES:
            return None
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None


def _normalize(name: str) -> str:
    return "." + name.lower()


def _preceding_doc_comment(lines: list[str], method_line_index: int) -> str:
    """The contiguous PHPDoc block (``/** ... */``) immediately above a method declaration, its
    comment markers stripped - empty when nothing but a doc comment does not sit directly above."""
    index = method_line_index - 1
    collected: list[str] = []
    while index >= 0 and lines[index].strip() and not lines[index].strip().startswith("/**"):
        collected.append(lines[index])
        index -= 1
    if index < 0 or not lines[index].strip().startswith("/**"):
        return ""
    collected.append(lines[index])
    collected.reverse()
    return "\n".join(_DOC_COMMENT_LINE.sub("", line) for line in collected)


def _named_declarations(text: str) -> list[tuple[str, str, int]]:
    """``(extension, direction, line_number)`` from every ``exportTo``/``importFrom``-shaped
    method name."""
    found: list[tuple[str, str, int]] = []
    for match in _NAMED_METHOD.finditer(text):
        verb, suffix = match.group(1), match.group(2)
        direction = "output" if verb in _OUTPUT_VERBS else "input"
        line = text.count("\n", 0, match.start()) + 1
        found.append((_normalize(suffix), direction, line))
    return found


def _bare_declarations(text: str) -> list[tuple[str, str, int]]:
    """``(extension, direction, line_number)`` from a class's bare ``save``/``load``/``open``,
    reading the extension out of the PHPDoc comment immediately above - the only place the real
    source states it, since the identifier itself carries no format name."""
    lines = text.splitlines()
    found: list[tuple[str, str, int]] = []
    for match in _BARE_METHOD.finditer(text):
        verb = match.group(1)
        direction = "output" if verb in _OUTPUT_BARE else "input"
        line = text.count("\n", 0, match.start()) + 1
        comment = _preceding_doc_comment(lines, line - 1)
        extension_match = _DOC_EXTENSION.search(comment)
        if extension_match is None:
            continue
        found.append((_normalize(extension_match.group(1)), direction, line))
    return found


def format_declarations(root: Path, tree_paths: list[str]) -> list[FormatDeclaration]:
    """Every public format-shaped method, read once and reported as both declaration and
    registration together (see this module's own docstring for why PHP's idiom, like Go's, gives
    no second, independent signal to corroborate the two readings against)."""
    declarations: list[FormatDeclaration] = []
    php_paths = [
        path
        for path in tree_paths
        if path.endswith(_SOURCE_SUFFIX)
        and not any(
            part in _IGNORED_DIRECTORIES or part.lower() in _NOT_THE_PRODUCT
            for part in path.split("/")[:-1]
        )
    ]
    for relative_path in php_paths:
        text = _read(root / relative_path)
        if text is None:
            continue
        found = [*_named_declarations(text), *_bare_declarations(text)]
        for extension, direction, line in found:
            declarations.append(
                FormatDeclaration(
                    extension=extension,
                    direction=None,
                    kind="declaration",
                    source_path=relative_path,
                    line=line,
                    detail=f"a public method states extension {extension!r}",
                )
            )
            declarations.append(
                FormatDeclaration(
                    extension=extension,
                    direction=direction,
                    kind="registration",
                    source_path=relative_path,
                    line=line,
                    detail=f"the same method is the only {direction} signal this reader has",
                )
            )
    return declarations
