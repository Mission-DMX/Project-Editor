r"""Parser for fish show-file application error logs.

Fish emits one ``\n``-terminated line per failing scene, shaped like::

    E003:SCENE_ID:<n>/Failed to configure filters in scene '<name>'.
    Reason: TYPE:<code>ID:'<filter_id>'REASON:<text>

One line may contain several ``TYPE:...`` markers; they all belong to the
``SCENE_ID:`` on that line. Filter IDs are unique per scene only, so scene
context is required to route a "Go to Filter" click to the right tab.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from model.filter import FilterTypeEnumeration

_SCENE_RE = re.compile(r"SCENE_ID:(\d+)")
_MARKER_RE = re.compile(
    r"TYPE:(-?\d+)ID:'([^']*)'REASON:(.*?)(?=TYPE:-?\d+ID:'|\Z)",
    re.DOTALL,
)


@dataclass(frozen=True)
class ParsedFishError:
    """A single filter-configuration failure extracted from a fish error log."""

    scene_id: int | None
    type_code: int
    type_name: str
    filter_id: str
    reason: str


_TYPE_NAME_BY_CODE: dict[int, str] = {
    int(member.value): name for name, member in FilterTypeEnumeration.__members__.items()
}


def _type_name(code: int) -> str:
    # FilterTypeEnumeration is an IntFlag, so unknown codes get synthesised into
    # pipe-joined pseudo-members instead of raising. Match against declared
    # members only; fall back to Unknown(<code>) for anything else.
    return _TYPE_NAME_BY_CODE.get(code, f"Unknown({code})")


def parse_fish_log(raw_log: str) -> list[ParsedFishError]:
    """Extract per-filter errors from a fish show-file apply log."""
    out: list[ParsedFishError] = []
    for line in raw_log.splitlines():
        sm = _SCENE_RE.search(line)
        scene_id = int(sm.group(1)) if sm else None
        for m in _MARKER_RE.finditer(line):
            code = int(m.group(1))
            out.append(ParsedFishError(
                scene_id=scene_id,
                type_code=code,
                type_name=_type_name(code),
                filter_id=m.group(2),
                reason=m.group(3).strip(),
            ))
    return out
