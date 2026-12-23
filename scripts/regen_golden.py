"""Rewrite the golden config files from the current code.

Only run this after the diff has been reviewed and accepted: a red golden is
never fixed by regenerating it.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from fabricgym_otg.ccl._config import derive_config  # noqa: E402
from tests.ccl.conftest import (  # noqa: E402
    l2_svi_one_host_topology,
    routed_two_hosts_topology,
)
from tests.ccl.test_config import GOLDEN_DIR, INPUTS  # noqa: E402


def main() -> None:
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    cases = {
        "routed_two_hosts.json": routed_two_hosts_topology(),
        "l2_one_host_two_ports.json": l2_svi_one_host_topology(),
    }
    for name, (eps, topo) in cases.items():
        path = GOLDEN_DIR / name
        path.write_text(json.dumps(derive_config(eps, topo, INPUTS), indent=2) + "\n")
        print("wrote", path, path.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
