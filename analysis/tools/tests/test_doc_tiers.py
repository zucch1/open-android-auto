"""Keep confidence tiers quoted in the protocol docs in step with the audit sidecars.

A table row under a Tier or Confidence heading must state the tier of the
message it names. "Confidence:" callouts, code comments and schema reference
lists must state the tier of the schema they link or introduce. In other prose,
a tier may only appear beside a link to an audit sidecar that records it.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterator

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
DOCS = sorted((ROOT / "docs/channels").glob("*.md")) + sorted((ROOT / "docs/interactions").glob("*.md"))

# Wire messages known only from a 17.3 trace. Without a sidecar they are Unverified.
NO_SCHEMA = {"AudioUnderflowNotification", "ActionTakenNotification"}
# Entries a Tier or Confidence column, or a callout, may hold in place of a tier.
NOT_A_TIER = {"confirmed-static", "deferred", "relocated"}

_TIER = r"(?:platinum|gold|silver|bronze|unverified|retracted)"
_TIER_CELL = re.compile(rf"\**({_TIER})\**", re.IGNORECASE)
_TIER_WORD = re.compile(rf"\b{_TIER}\b", re.IGNORECASE)
_CALLOUT = re.compile(r"[>\s]*\**confidence\**:\**\s*\**([^\s*]*)", re.IGNORECASE)
_COMMENT = re.compile(r"\s*// confidence:\s*(\S*)", re.IGNORECASE)
_PROTO_LINK = re.compile(r"\]\(([^)]+\.proto)\)")
_RATING = re.compile(r"\b(?:platinum|gold|silver|bronze)\b", re.IGNORECASE)
_AUDIT_LINK = re.compile(r"\]\(([^)]+\.audit\.yaml)\)")
_DECLARATION = re.compile(r"^(?:message|enum) (\w+)", re.MULTILINE)


def _sidecar_tier(path: Path) -> str:
    return yaml.safe_load(path.read_text(encoding="utf-8")).get("confidence", "unverified")


def _tiers_by_name() -> dict[str, dict[str, str]]:
    """Map each published name to {schema file stem: tier}."""
    tiers: dict[str, dict[str, str]] = {}
    for proto in sorted((ROOT / "oaa").rglob("*.proto")):
        sidecar = proto.with_suffix(".audit.yaml")
        tier = _sidecar_tier(sidecar) if sidecar.exists() else "unverified"
        for name in _DECLARATION.findall(proto.read_text(encoding="utf-8")):
            tiers.setdefault(name, {})[proto.stem] = tier
    return tiers


TIERS = _tiers_by_name()


def _published_tiers(name: str, label: str = "") -> set[str]:
    """Tiers of a name. "(enum)" picks the enum when a data message shares it."""
    files = TIERS.get(name, {})
    enums = {stem: tier for stem, tier in files.items() if stem.endswith("Enum")}
    return set((enums if "(enum)" in label and enums else files).values())


def _linked_tiers(doc: Path, line: str) -> set[str] | str:
    """Return the tiers of every linked sidecar, or a problem description."""
    found = set()
    for link in _AUDIT_LINK.findall(line):
        path = (doc.parent / link).resolve()
        if not path.is_file():
            return f"links a missing sidecar {link}"
        found.add(_sidecar_tier(path))
    return found


def _linked_names(doc: Path, line: str) -> set[str]:
    """Names declared by the schemas beside the linked sidecars."""
    names: set[str] = set()
    for link in _AUDIT_LINK.findall(line):
        proto = Path(str((doc.parent / link).resolve()).replace(".audit.yaml", ".proto"))
        names.update(_DECLARATION.findall(proto.read_text(encoding="utf-8")))
    return names


def _row_problem(cells: list[str], tier_column: int | None) -> tuple[str, str] | None:
    """Check what a table row says outside its tier column."""
    others = " | ".join(cell for i, cell in enumerate(cells) if i != tier_column)
    if rating := _RATING.search(others):
        return f"states {rating[0]!r} outside a tier column", ""
    if "retracted" not in " ".join(cells).lower():
        return None
    for name, kind in re.findall(r"~~`?(\w+)`?\s*(\(enum\))?", " | ".join(cells)):
        # A retracted message may share its name with a live enum, and the reverse.
        live = {
            tier for stem, tier in TIERS.get(name, {}).items()
            if stem.endswith("Enum") == bool(kind) and tier != "retracted"
        }
        if live:
            return f"{name} is still published, not retracted", "/".join(sorted(live))
    return None


def _pair_problem(doc: Path, line: str) -> str | None:
    """Describe a schema link sitting beside another schema's sidecar link."""
    protos = {(doc.parent / link).resolve() for link in _PROTO_LINK.findall(line)}
    audits = {
        Path(str((doc.parent / link).resolve()).replace(".audit.yaml", ".proto"))
        for link in _AUDIT_LINK.findall(line)
    }
    if protos and audits - protos:
        return f"pairs a schema with the sidecar of {sorted(p.stem for p in audits - protos)}"
    return None


def _prose_problem(doc: Path, line: str) -> tuple[str, str] | None:
    """Check a tier stated outside tables and code. Returns (problem, expected)."""
    linked = _linked_tiers(doc, line)
    if isinstance(linked, str):
        return linked, ""
    callout = _CALLOUT.match(line)
    if callout and callout[1].lower() in NOT_A_TIER:
        return None
    if callout and not _TIER_CELL.fullmatch(callout[1]):
        return f"{callout[1]!r} is not a tier", ""
    stated = {callout[1].lower()} if callout else {t.lower() for t in _TIER_WORD.findall(line)}
    if not stated:
        return None
    if not linked and line.lstrip().startswith("- "):
        for link in _PROTO_LINK.findall(line):
            sidecar = (doc.parent / link).resolve().with_suffix(".audit.yaml")
            linked.add(_sidecar_tier(sidecar) if sidecar.is_file() else "unverified")
    if linked:
        return None if stated == linked else (f"states {sorted(stated)}", "/".join(sorted(linked)))
    # Without a sidecar, "unverified" and "retracted" are ordinary words or an honest rating.
    if stated - {"unverified", "retracted"}:
        return "states a tier without linking an audit sidecar", "unverified"
    return None


def _callout_problems(doc: Path) -> Iterator[tuple[int, str, str]]:
    """Check each callout against the schema samples in the section it covers.

    A callout covers everything up to the next callout or the next heading that
    is not below its own.
    """
    sections: list[tuple[int, str, int, list[str]]] = []
    level = 0
    in_code = in_section = False
    for number, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
        if line.startswith("```"):
            in_code = not in_code
        elif in_code:
            declaration = re.match(r"\s*(?:message|enum) (\w+)", line)
            if declaration and in_section:
                sections[-1][3].append(declaration[1])
        elif heading := re.match(r"#+", line):
            level = len(heading[0])
            in_section = in_section and level > sections[-1][2]
        elif _CALLOUT.match(line):
            sections.append((number, line, level, []))
            in_section = True

    for number, line, _, declared in sections:
        tier = _CALLOUT.match(line)[1].lower()
        if not declared or isinstance(_linked_tiers(doc, line), str):
            continue
        if names := _linked_names(doc, line):
            if not names & set(declared):
                yield number, f"links a sidecar for a schema without {declared[0]}", ""
        elif _TIER_CELL.fullmatch(tier):
            expected = _published_tiers(declared[0])
            if expected and tier not in expected:
                yield number, f"{declared[0]} is not {tier}", "/".join(sorted(expected))


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def problems(doc: Path) -> Iterator[tuple[int, str, str]]:
    """Yield (line number, problem, expected tier) for one document."""
    columns: tuple[int, int] | None = None
    in_table = in_code = False
    pending: tuple[int, str] | None = None
    for number, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
        if line.startswith("```"):
            in_code, pending = not in_code, None
            continue
        if in_code:
            comment = _COMMENT.match(line)
            declaration = re.match(r"\s*(?:message|enum) (\w+)", line)
            if comment:
                if _TIER_CELL.fullmatch(comment[1]):
                    pending = (number, comment[1].lower())
                else:
                    yield number, f"{comment[1]!r} is not a tier", ""
            elif declaration and pending:
                expected = _published_tiers(declaration[1])
                if pending[1] not in expected:
                    yield pending[0], f"{declaration[1]} is not {pending[1]}", "/".join(sorted(expected))
                pending = None
            continue

        mismatch = _pair_problem(doc, line)
        if mismatch:
            yield number, mismatch, ""
            continue

        if line.startswith("|"):
            cells = _cells(line)
            if not in_table:
                in_table = True
                tier = next((i for i, c in enumerate(cells) if c in ("Tier", "Confidence")), None)
                columns = None
                if tier is not None and "Message" in cells:
                    columns = (cells.index("Message"), tier)
                elif tier is not None:
                    yield number, "tier column without a Message column", ""
                continue
            if set(line) <= set("|-: "):
                continue
            row_problem = _row_problem(cells, columns[1] if columns else None)
            if row_problem:
                yield number, *row_problem
                continue
            if columns is None:
                continue
            if max(columns) >= len(cells):
                yield number, "row is missing its tier", ""
                continue
            stated = _TIER_CELL.fullmatch(cells[columns[1]])
            if not stated:
                if cells[columns[1]].strip("*").lower() not in NOT_A_TIER:
                    yield number, f"{cells[columns[1]]!r} is not a tier", ""
                continue
            label, tier = cells[columns[0]], stated[1].lower()
            linked = _linked_tiers(doc, line)
            if isinstance(linked, str):
                yield number, linked, ""
                continue
            if label.startswith("~~"):
                if tier != "retracted":
                    yield number, f"struck-out {label} is not marked Retracted", "retracted"
                continue
            name = re.match(r"\w+", label.strip("`*"))
            if name is None or (name[0] not in TIERS and name[0] not in NO_SCHEMA and tier != "retracted"):
                yield number, f"{label} is not a published message", "retracted, or listed in NO_SCHEMA"
                continue
            if linked and name[0] in TIERS and name[0] not in _linked_names(doc, line):
                yield number, f"links a sidecar for a schema without {name[0]}", ""
                continue
            unlisted = "unverified" if name[0] in NO_SCHEMA else tier
            expected = linked or _published_tiers(name[0], label) or {unlisted}
            if expected != {tier}:
                yield number, f"{name[0]} is not {tier}", "/".join(sorted(expected))
            continue

        in_table, columns = False, None
        problem = _prose_problem(doc, line)
        if problem:
            yield number, *problem
    yield from _callout_problems(doc)


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.relative_to(ROOT / "docs").as_posix())
def test_documented_tiers_match_sidecars(doc):
    found = [f"{doc.relative_to(ROOT)}:{n}: {what} (expected: {want or 'see rule'})" for n, what, want in problems(doc)]
    assert not found, "\n".join(found)


def test_emptied_schemas_have_retracted_sidecars():
    stale = []
    for sidecar in sorted((ROOT / "oaa").rglob("*.audit.yaml")):
        text = Path(str(sidecar).replace(".audit.yaml", ".proto")).read_text(encoding="utf-8")
        if "RETRACTED" in text and not _DECLARATION.search(text) and _sidecar_tier(sidecar) != "retracted":
            stale.append(sidecar.relative_to(ROOT).as_posix())
    assert not stale


@pytest.mark.parametrize(("row", "problem"), [
    ("| VideoFocusRequest | Gold | [a]({video}/VideoFocusRequestMessage.audit.yaml) |", None),
    ("| VideoFocusRequest | Silver | [a]({video}/VideoFocusRequestMessage.audit.yaml) |", "is not silver"),
    ("| VideoFocusRequest | Silver (trace) | -- |", "is not a tier"),
    ("| VideoFocusMode | Gold | [a]({video}/VideoFocusRequestMessage.audit.yaml) |", "schema without VideoFocusMode"),
    ("| VideoFocusRequest | Gold | [a]({video}/Missing.audit.yaml) |", "missing sidecar"),
    ("| ActionTakenNotification | Bronze | -- |", "is not bronze"),
    ("| NoSuchMessage | Silver | -- |", "not a published message"),
    ("| ~~VideoFocusRequest~~ | Retracted | [a]({video}/VideoFocusRequestMessage.audit.yaml) |", "still published"),
    ("| ~~PhoneStatusChannel~~ | Retracted | -- |", "still published"),
    ("| ~~AudioFocusState~~ | Retracted | -- |", None),
    ("| PingRequest | Silver | Gold (proto structure) |", "outside a tier column"),
    ("| Condition | Evidence |\n|---|---|\n| Missing timestamp | Gold (proto structure) |", "outside a tier column"),
    ("| ID | Message | Purpose |\n|---|---|---|\n| -- | ~~PhoneStatusChannel~~ | **RETRACTED** |", "still published"),
    ("VideoFocusRequest is Gold.", "without linking"),
    ("VideoFocusRequest is gold.", "without linking"),
    ("> Confidence: Gold -- see [a]({video}/VideoFocusRequestMessage.audit.yaml)", None),
    ("> Confidence: Unverified -- see [a]({video}/VideoFocusRequestMessage.audit.yaml)", "states ['unverified']"),
    ("> Confidence: silver -- see [a]({video}/VideoFocusRequestMessage.audit.yaml)", "states ['silver']"),
    ("> Confidence: High", "is not a tier"),
    ("- [p]({video}/VideoFocusRequestMessage.proto) + [a]({video}/VideoFocusRequestMessage.audit.yaml) -- Gold", None),
    ("- [p]({video}/VideoFocusRequestMessage.proto) + [a]({video}/VideoFocusRequestMessage.audit.yaml) -- Unverified",
     "states ['unverified']"),
    ("- [p]({video}/VideoFocusRequestMessage.proto) + [a]({video}/VideoFocusIndicationMessage.audit.yaml) -- Gold",
     "pairs a schema"),
    ("- [p]({video}/VideoFocusRequestMessage.proto) -- Unverified", "states ['unverified']"),
    ("> Confidence: Gold -- see [a]({video}/VideoFocusIndicationMessage.audit.yaml)\n\n"
     "```protobuf\nmessage VideoFocusRequest {{\n```", "schema without VideoFocusRequest"),
    ("> Confidence: Unverified\n\n```protobuf\nmessage VideoFocusRequest {{\n```", "is not unverified"),
    ("```protobuf\n// confidence: Silver\nmessage VideoFocusRequest {{\n```", "is not silver"),
    ("```protobuf\n// confidence: high\nmessage VideoFocusRequest {{\n```", "is not a tier"),
])
def test_checker_rejects_wrong_labels(tmp_path, row, problem):
    doc = tmp_path / "doc.md"
    table = "| Message | Tier | Audit File |\n|---|---|---|\n" if row.startswith("|") and "\n" not in row else ""
    doc.write_text(table + row.format(video=ROOT / "oaa/video") + "\n")
    found = [what for _, what, _ in problems(doc)]
    assert (not found) if problem is None else (len(found) == 1 and problem in found[0]), found
