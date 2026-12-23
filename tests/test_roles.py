from importlib.metadata import entry_points

from fabricgym_otg import _roles


def test_role_names():
    assert [r.name for r in _roles.ROLES] == [
        "otg.collective_summary",
        "otg.collective_iterations",
        "otg.flow_metrics",
        "otg.qp_metrics",
        "otg.port_metrics",
    ]


def test_roles_entry_point():
    (ep,) = entry_points(group="fabricgym.roles", name="otg")
    assert ep.load() is _roles.ROLES


def test_qp_role_requires_latency_and_ranks():
    qp = next(r for r in _roles.ROLES if r.name == _roles.QP_METRICS)
    names = {c.name for c in qp.schema.columns}
    assert {
        "data_size_bytes",
        "source_rank",
        "destination_rank",
        "min_latency_ns",
        "avg_latency_ns",
        "max_latency_ns",
    } <= names


def test_every_required_column_is_an_otg_metric_field():
    import snappi

    m = snappi.api().metrics_response().collective_communications_metrics.single_collective
    otg_fields = {
        _roles.COLLECTIVE_SUMMARY: m.summary.add(),
        _roles.COLLECTIVE_ITERATIONS: m.iteration.add(),
        _roles.FLOW_METRICS: m.flows.add(),
        _roles.QP_METRICS: m.qpairs.add(),
        _roles.PORT_METRICS: m.ports.add(),
    }
    for role in _roles.ROLES:
        allowed = set(otg_fields[role.name]._TYPES)
        assert {c.name for c in role.schema.columns} <= allowed, role.name
