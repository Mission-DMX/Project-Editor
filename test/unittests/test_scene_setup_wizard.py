"""Fish-side integration test for the Theater Scene Wizard pipeline.

Picks random OFL fixtures, patches multiple copies of each into a show, runs
:func:`controller.show_manipulation.scene_setup.build_property_cue_scene` and
checks the resulting show applies to a live fish instance. Mirrors the
pattern of ``test_fixture_to_filter_fish.py`` (constructs its own
``QApplication`` via ``execute_board_configuration`` — only one test module
per process can do this).
"""

from __future__ import annotations

import logging
import os
import random
import unittest
from logging import basicConfig, getLogger
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QApplication

import proto.UniverseControl_pb2
from controller.show_manipulation.scene_setup import build_property_cue_scene
from controller.utils.fixture_library import ensure_fixture_library
from model import BoardConfiguration
from model.ofl.fixture import load_fixture, make_used_fixture
from model.ofl.ofl_fixture import MatrixChannelInsert
from model.universe import Universe
from test.unittests.utilities import execute_board_configuration

if TYPE_CHECKING:
    from model.ofl.fixture import UsedFixture
    from model.ofl.ofl_fixture import OflFixture

logger = getLogger(__name__)

_OFL_CACHE_DIR = os.environ.get("MDMX_OFL_CACHE", "/tmp/mdmx-ofl-cache")

# Random seed picked so test runs are reproducible; failures identify the
# iteration index so re-running with a different seed is straightforward.
_RANDOM_SEED = 0xC0FFEE


def _load_ofl_fixtures(fixtures_path: str) -> list[OflFixture]:
    """Load every OFL fixture under ``fixtures_path``, ignoring malformed files."""
    results: list[OflFixture] = []
    for manufacturer_name in sorted(os.listdir(fixtures_path)):
        if manufacturer_name.startswith(".") or manufacturer_name.endswith(".json"):
            continue
        manufacturer_dir = os.path.join(fixtures_path, manufacturer_name)
        if not os.path.isdir(manufacturer_dir):
            continue
        for filename in sorted(os.listdir(manufacturer_dir)):
            if not filename.endswith(".json"):
                continue
            fixture_file = os.path.join(manufacturer_dir, filename)
            try:
                results.append(load_fixture(fixture_file))
            except Exception:  # noqa: BLE001 - OFL cache has misc junk
                continue
    return results


def _mode_channel_count(fixture: OflFixture, mode_index: int) -> int | None:
    """Return the fixed channel count of ``mode_index`` or None if it uses a matrix insert."""
    mode = fixture.modes[mode_index]
    if any(isinstance(c, MatrixChannelInsert) for c in mode.channels):
        return None
    return len(mode.channels)


def _usable_fixtures(ofl_fixtures: list[OflFixture]) -> list[tuple[OflFixture, int, int]]:
    """Filter to fixtures whose first mode has between 1 and 32 flat channels."""
    out: list[tuple[OflFixture, int, int]] = []
    for ofl_fixture in ofl_fixtures:
        if not ofl_fixture.modes:
            continue
        channel_count = _mode_channel_count(ofl_fixture, 0)
        if channel_count is None or channel_count < 1 or channel_count > 32:
            continue
        out.append((ofl_fixture, 0, channel_count))
    return out


class SceneSetupWizardTest(unittest.TestCase):
    """End-to-end validation: scene pipeline output must be accepted by fish."""

    @classmethod
    def setUpClass(cls) -> None:
        """Download the OFL library (cached) and build the pool of usable fixtures."""
        basicConfig(level=logging.INFO)
        # The pipeline eventually imports view-side modules (via vfilter_factory
        # ↦ show_ui_widgets) whose module bodies instantiate Qt widgets; those
        # abort without a live QApplication. ``execute_board_configuration``
        # also expects to reuse an existing QApplication instance.
        cls._qapp = QApplication.instance() or QApplication([])
        fixtures_path = ensure_fixture_library(_OFL_CACHE_DIR)
        if not os.path.isdir(fixtures_path):
            raise unittest.SkipTest(
                f"OFL fixture library not available at {fixtures_path}; "
                f"set MDMX_OFL_CACHE to a writable path with network access.",
            )
        ofl_fixtures = _load_ofl_fixtures(fixtures_path)
        cls._pool = _usable_fixtures(ofl_fixtures)
        if len(cls._pool) < 3:
            raise unittest.SkipTest(
                f"Need at least 3 usable OFL fixtures; found {len(cls._pool)} at {fixtures_path}.",
            )
        logger.info("Loaded %d usable OFL fixtures for scene wizard test pool.", len(cls._pool))

    def test_random_fixture_selections_apply_to_fish(self) -> None:
        """Run the pipeline 10 times with random selections and assert each applies."""
        rng = random.Random(_RANDOM_SEED)

        for run in range(10):
            with self.subTest(run=run):
                show = BoardConfiguration()
                fixtures = self._patch_random_fixtures(show, rng)
                build_property_cue_scene(
                    show,
                    f"Random scene {run}",
                    fixtures,
                    cue_names=["Cue 1", "Cue 2"],
                )
                self.assertTrue(
                    execute_board_configuration(show, cycles=5),
                    f"Run {run}: show failed to apply to fish",
                )

    def _patch_random_fixtures(
        self, show: BoardConfiguration, rng: random.Random,
    ) -> list[UsedFixture]:
        """Pick 3 OFL fixtures and patch 3-5 copies of each, auto-wrapping universes."""
        picks = rng.sample(self._pool, 3)
        fixtures: list[UsedFixture] = []
        universe_id = 1
        next_start = 0
        self._declare_universe(universe_id)
        for ofl_fixture, mode_index, channel_count in picks:
            copies = rng.randint(3, 5)
            for _ in range(copies):
                if next_start + channel_count > 512:
                    universe_id += 1
                    next_start = 0
                    self._declare_universe(universe_id)
                uf = make_used_fixture(
                    show, ofl_fixture, mode_index=mode_index,
                    universe_id=universe_id, start_index=next_start,
                    uuid=None, color=None,
                )
                fixtures.append(uf)
                next_start += channel_count
        return fixtures

    @staticmethod
    def _declare_universe(universe_id: int) -> None:
        """Declare an ArtNet universe pointing at localhost (required by fish)."""
        Universe(
            proto.UniverseControl_pb2.Universe(
                id=universe_id,
                remote_location=proto.UniverseControl_pb2.Universe.ArtNet(
                    ip_address="127.0.0.1", port=6454, universe_on_device=universe_id - 1,
                ),
            ),
        )


if __name__ == "__main__":
    unittest.main()
