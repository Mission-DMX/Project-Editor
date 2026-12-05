"""Lightweight stand-in for a real ``UsedFixture`` for custom fake fixtures.

The property pane's ``fixture_lookup`` contract returns ``list[UsedFixture]``
so that ``discover_capabilities`` and the per-fixture editor configuration
(color segments, gobo wheels, …) can run uniformly. Custom fake fixtures
have no OFL definition, so we hand back a tiny duck-typed object whose only
job is to be recognisable by the property pane, which special-cases it to
enable the Dimmer and Color tabs. ``discover_capabilities`` sees no
fixture_channels and returns an empty set, which is harmless -- the pane's
escape hatch kicks in before that result gates anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CustomFixtureStub:
    """Minimal fixture-like record for custom fake fixtures.

    ``uuid`` is the custom fixture's stable id; ``name`` / ``name_on_stage``
    mirror the user-authored name so any helper that walks the standard
    attributes finds a reasonable label.
    """

    uuid: str
    name: str
    name_on_stage: str = ""
    fixture_channels: tuple = field(default_factory=tuple)

    def __post_init__(self) -> None:
        # Mirror the display name into ``name_on_stage`` when the caller
        # didn't set it explicitly, so lookups that prefer ``name_on_stage``
        # (matching the ordinary UsedFixture fallback chain) resolve.
        if not self.name_on_stage:
            object.__setattr__(self, "name_on_stage", self.name)
