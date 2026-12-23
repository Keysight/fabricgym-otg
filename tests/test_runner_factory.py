from __future__ import annotations

from fabricgym.workloads import RuntimeContext

from fabricgym_otg.ccl._runner import CclRunner, workload_definition


def test_runner_factory_builds_a_runner(tmp_path):
    runner = workload_definition.runner_factory(RuntimeContext(artifacts_dir=tmp_path))
    assert isinstance(runner, CclRunner)
