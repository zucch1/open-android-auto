"""Keep confidence tiers quoted in the protocol docs in step with the audit sidecars.

A table row under a Tier or Confidence heading must state the tier of the
message it names. Anywhere else, a tier may only appear beside a link to an
audit sidecar that records it.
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
# Entries a Tier or Confidence column may hold in place of a tier.
NOT_A_TIER = {"confirmed-static", "deferred", "relocated"}

_TIER = r"(?:platinum|gold|silver|bronze|unverified|retracted)"
_TIER_CELL = re.compile(rf"\**({_TIER})\**", re.IGNORECASE)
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
            comment = re.match(rf"\s*// confidence: ({_TIER})", line)
            declaration = re.match(r"\s*(?:message|enum) (\w+)", line)
            if comment:
                pending = (number, comment[1])
            elif declaration and pending:
                expected = _published_tiers(declaration[1])
                if pending[1] not in expected:
                    yield pending[0], f"{declaration[1]} is not {pending[1]}", "/".join(sorted(expected))
                pending = None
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
            if columns is None or set(line) <= set("|-: "):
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
            if linked and tier != "retracted" and name[0] not in _linked_names(doc, line):
                yield number, f"links a sidecar for a schema without {name[0]}", ""
                continue
            unlisted = "unverified" if name[0] in NO_SCHEMA else tier
            expected = linked or _published_tiers(name[0], label) or {unlisted}
            if expected != {tier}:
                yield number, f"{name[0]} is not {tier}", "/".join(sorted(expected))
            continue

        in_table, columns = False, None
        stated_tiers = {t.lower() for t in re.findall(r"\b(Platinum|Gold|Silver|Bronze)\b", line)}
        if stated_tiers:
            linked = _linked_tiers(doc, line)
            if isinstance(linked, str):
                yield number, linked, ""
            elif not linked:
                yield number, "states a tier without linking an audit sidecar", ""
            elif stated_tiers != linked:
                yield number, f"states {sorted(stated_tiers)}", "/".join(sorted(linked))


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.relative_to(ROOT / "docs").as_posix())
def test_documented_tiers_match_sidecars(doc):
    found = [f"{doc.relative_to(ROOT)}:{n}: {what} (expected: {want or 'see rule'})" for n, what, want in problems(doc)]
    assert not found, "\n".join(found)


@pytest.mark.parametrize(("row", "problem"), [
    ("| VideoFocusRequest | Gold | [a]({video}/VideoFocusRequestMessage.audit.yaml) |", None),
    ("| VideoFocusRequest | Silver | [a]({video}/VideoFocusRequestMessage.audit.yaml) |", "is not silver"),
    ("| VideoFocusRequest | Silver (trace) | -- |", "is not a tier"),
    ("| VideoFocusMode | Gold | [a]({video}/VideoFocusRequestMessage.audit.yaml) |", "schema without VideoFocusMode"),
    ("| VideoFocusRequest | Gold | [a]({video}/Missing.audit.yaml) |", "missing sidecar"),
    ("| ActionTakenNotification | Bronze | -- |", "is not bronze"),
    ("| NoSuchMessage | Silver | -- |", "not a published message"),
    ("VideoFocusRequest is Gold.", "without linking"),
])
def test_checker_rejects_wrong_labels(tmp_path, row, problem):
    doc = tmp_path / "doc.md"
    table = "| Message | Tier | Audit File |\n|---|---|---|\n" if row.startswith("|") else ""
    doc.write_text(table + row.format(video=ROOT / "oaa/video") + "\n")
    found = [what for _, what, _ in problems(doc)]
    assert (not found) if problem is None else (len(found) == 1 and problem in found[0]), found
