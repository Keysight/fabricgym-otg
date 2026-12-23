import pytest

from fabricgym_otg.ccl._validation import CclValidationError, render_location, validate

TEMPLATE = "{control_address};{port_id}"


def test_validate_returns_addresses_in_order(routed_two_hosts):
    eps, topo = routed_two_hosts
    got = validate(eps, topo, port_location=TEMPLATE)
    assert [a.ip for a in got] == ["10.21.1.2", "10.22.1.2"]


def test_validate_accepts_l2_and_fabric_ip_fixtures(l2_svi_one_host, fabric_ip_only_hosts):
    for eps, topo in (l2_svi_one_host, fabric_ip_only_hosts):
        assert len(validate(eps, topo, port_location=TEMPLATE)) == len(eps)


def test_all_problems_reported_together(routed_two_hosts):
    eps, topo = routed_two_hosts
    bad = eps[1].model_copy(update={"name": "ghost", "port_id": "99"})
    with pytest.raises(CclValidationError) as ei:
        validate([bad], topo, port_location=TEMPLATE)
    assert len(ei.value.problems) == 2
    assert "at least 2 endpoints" in ei.value.problems[0]
    assert "ghost/99: no IPv4 address" in ei.value.problems[1]
    assert str(ei.value) == "\n".join(ei.value.problems)


def test_unknown_template_field(routed_two_hosts):
    eps, topo = routed_two_hosts
    with pytest.raises(CclValidationError) as ei:
        validate(eps, topo, port_location="{bogus};{port_id}")
    assert len(ei.value.problems) == 1
    assert "{bogus}" in ei.value.problems[0]


def test_duplicate_location(routed_two_hosts):
    eps, topo = routed_two_hosts
    with pytest.raises(CclValidationError) as ei:
        validate(eps, topo, port_location="{kind}")
    assert len(ei.value.problems) == 1
    assert "host1/11" in ei.value.problems[0] and "host2/12" in ei.value.problems[0]


def test_a_hosts_endpoints_must_be_consecutive(routed_two_hosts):
    # OTG numbers ranks by device then ethernet order; one device per host
    # can keep the endpoints' rank order only if each host's ranks are
    # consecutive.
    eps, topo = routed_two_hosts
    again = eps[0].model_copy(update={"port_id": "13"})
    with pytest.raises(CclValidationError) as ei:
        validate([eps[0], eps[1], again], topo, port_location=TEMPLATE)
    assert any("host1" in p and "consecutive" in p and "rank 2" in p for p in ei.value.problems), (
        ei.value.problems
    )


def test_single_endpoint_rejected(routed_two_hosts):
    eps, topo = routed_two_hosts
    with pytest.raises(CclValidationError, match="at least 2 endpoints"):
        validate(eps[:1], topo, port_location=TEMPLATE)


def test_gateway_outside_subnet(routed_two_hosts):
    eps, topo = routed_two_hosts
    # Strip the declared switch-side addresses: no gateway can be found.
    addressing = topo.addressing.model_copy(
        update={"links": [k for k in topo.addressing.links if k.node.startswith("host")]}
    )
    topo = topo.model_copy(update={"addressing": addressing})
    with pytest.raises(CclValidationError) as ei:
        validate(eps, topo, port_location=TEMPLATE)
    assert len(ei.value.problems) == 2
    assert "10.21.1.0/30" in ei.value.problems[0]


def test_render_location(routed_two_hosts):
    eps, _ = routed_two_hosts
    assert render_location(TEMPLATE, eps[0].model_copy(update={"port_id": "12"})) == "10.1.1.1;12"
