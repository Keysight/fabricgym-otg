"""The packages' export lists are the documented public surface, exactly."""

from __future__ import annotations


def test_ccl_exports_exactly_the_public_surface():
    import fabricgym_otg.ccl as ccl

    assert set(ccl.__all__) == {
        "CclParams",
        "CclSession",
        "workload_definition",
        "workload_result",
        "helpers",
        "OtgSiteError",
        "OtgSiteSettings",
        "site_settings",
    }
    for name in ccl.__all__:
        assert getattr(ccl, name) is not None


def test_top_level_package_exports_nothing():
    import fabricgym_otg

    assert fabricgym_otg.__all__ == []
