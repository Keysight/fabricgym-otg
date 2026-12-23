"""``model_problem`` and ``require_model`` name why a snappi cannot run ccl."""

from __future__ import annotations

import builtins
import sys
import types
from importlib.metadata import PackageNotFoundError

import pytest

from fabricgym_otg.ccl import _snappi

pytestmark = pytest.mark.unit


def _fake_snappi(monkeypatch, config: type) -> None:
    monkeypatch.setitem(sys.modules, "snappi", types.SimpleNamespace(Config=config))


def test_the_public_snappi_carries_the_model():
    assert _snappi.model_problem() is None
    _snappi.require_model()


def test_a_missing_snappi_is_named(monkeypatch):
    monkeypatch.setitem(sys.modules, "snappi", None)  # an import then raises ImportError
    assert _snappi.model_problem() == "snappi is not installed"


def test_a_snappi_that_fails_to_import_is_named(monkeypatch):
    real_import = builtins.__import__

    def failing(name, *args, **kwargs):
        if name == "snappi":
            raise RuntimeError("generated code is newer than grpcio")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "snappi", raising=False)
    monkeypatch.setattr(builtins, "__import__", failing)
    assert _snappi.model_problem() == (
        "snappi fails to import (RuntimeError: generated code is newer than grpcio)"
    )


def test_a_snappi_without_the_model_names_its_version(monkeypatch):
    _fake_snappi(monkeypatch, type("Config", (), {}))
    monkeypatch.setattr(_snappi, "version", lambda name: "1.0.0")
    problem = _snappi.model_problem()
    assert problem is not None and problem.startswith("snappi 1.0.0 has no OTG")


def test_a_snappi_without_metadata_is_still_named(monkeypatch):
    _fake_snappi(monkeypatch, type("Config", (), {}))

    def missing(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr(_snappi, "version", missing)
    problem = _snappi.model_problem()
    assert problem is not None and problem.startswith("the installed snappi has no OTG")


def test_require_model_refuses_with_the_reason(monkeypatch):
    _fake_snappi(monkeypatch, type("Config", (), {}))
    with pytest.raises(RuntimeError, match=r"cannot run: .*collective_communications model"):
        _snappi.require_model()
