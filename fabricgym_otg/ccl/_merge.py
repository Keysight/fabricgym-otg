"""Deep merge of snappi-config-shaped dicts."""

import copy
from collections.abc import Mapping
from typing import Any


def _merge(base: Any, override: Any) -> Any:
    if isinstance(base, Mapping) and isinstance(override, Mapping):
        out = {k: copy.deepcopy(v) for k, v in base.items()}
        for key, value in override.items():
            out[key] = _merge(base[key], value) if key in base else copy.deepcopy(value)
        return out
    if isinstance(base, list) and isinstance(override, list):
        out_list = [copy.deepcopy(v) for v in base]
        for i, value in enumerate(override):
            if i >= len(out_list):
                out_list.append(copy.deepcopy(value))
            elif value is not None:
                out_list[i] = _merge(out_list[i], value)
        return out_list
    return copy.deepcopy(override)


def merge_config(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Return ``override`` merged over ``base`` without mutating either.

    Maps merge recursively; lists merge element-wise by position (a ``None``
    override element keeps the base element, extra override elements append,
    non-dict elements replace); scalars replace.
    """
    result: dict[str, Any] = _merge(base, override)
    return result
