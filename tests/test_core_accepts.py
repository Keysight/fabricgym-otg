"""Core accepts every entry point this plugin declares."""

from __future__ import annotations

from importlib.metadata import distribution

from fabricgym import testing


def test_core_accepts_the_plugin() -> None:
    assert testing.plugin_problems("fabricgym-otg") == []


def test_distribution_declares_exactly_the_otg_namespace() -> None:
    eps = [
        e for e in distribution("fabricgym-otg").entry_points if e.group == "fabricgym.namespace"
    ]
    assert [(e.name, e.value) for e in eps] == [("otg", "fabricgym_otg")]
