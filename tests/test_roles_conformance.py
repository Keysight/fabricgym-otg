"""Every source this plugin publishes fills the role it claims."""

from __future__ import annotations

import pytest
from fabricgym import testing
from fabricgym.reporting import RunDataLoader

from fabricgym_otg._roles import ROLES
from fabricgym_otg.ccl._reporting import SOURCES

pytestmark = pytest.mark.unit

BOUND = [(binding.role, spec) for spec in SOURCES for binding in spec.provides]


def test_every_role_has_exactly_one_source():
    assert sorted(role for role, _ in BOUND) == sorted(r.name for r in ROLES)


@pytest.mark.parametrize(("role", "spec"), BOUND, ids=[role for role, _ in BOUND])
def test_each_source_fills_its_role(run_two_sizes, role, spec):
    frame = spec.builder(RunDataLoader(run_two_sizes))
    assert frame is not None and not frame.empty
    role_spec = next(r for r in ROLES if r.name == role)
    assert testing.role_violations(frame, role_spec) == []
