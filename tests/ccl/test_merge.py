import copy

from fabricgym_otg.ccl._merge import merge_config
from fabricgym_otg.ccl._params import CclParams


def test_maps_merge_recursively():
    assert merge_config({"a": {"b": 1, "c": 2}}, {"a": {"c": 3}}) == {"a": {"b": 1, "c": 3}}


def test_lists_merge_by_position():
    base = {"ports": [{"name": "p0", "location": "x"}, {"name": "p1"}]}
    out = merge_config(base, {"ports": [None, {"location": "y"}]})
    assert out["ports"] == [{"name": "p0", "location": "x"}, {"name": "p1", "location": "y"}]


def test_longer_override_appends():
    out = merge_config({"l": [{"a": 1}]}, {"l": [None, {"b": 2}, {"c": 3}]})
    assert out["l"] == [{"a": 1}, {"b": 2}, {"c": 3}]


def test_non_dict_list_element_replaces():
    assert merge_config({"l": [1, 2, 3]}, {"l": [9]}) == {"l": [9, 2, 3]}


def test_scalar_replaces_and_new_keys_added():
    assert merge_config({"a": 1}, {"a": 2, "b": 3}) == {"a": 2, "b": 3}


def test_inputs_not_mutated():
    base = {"a": {"b": [{"x": 1}]}}
    override = {"a": {"b": [{"y": 2}, {"z": 3}]}}
    b0, o0 = copy.deepcopy(base), copy.deepcopy(override)
    out = merge_config(base, override)
    out["a"]["b"][1]["z"] = 99
    assert base == b0 and override == o0


def test_params_defaults_frozen_and_forbid_extra():
    import pydantic
    import pytest

    p = CclParams()
    assert p.config == {}
    with pytest.raises(pydantic.ValidationError):
        CclParams(bogus=1)  # type: ignore[call-arg]
    with pytest.raises(pydantic.ValidationError):
        p.config = {}  # type: ignore[misc]
