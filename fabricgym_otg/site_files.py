"""The ``fabricgym.site_files`` hook: the OTG plugin owns no files, only the block's schema."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from fabricgym_otg.ccl._site import OtgSiteSettings


def site_files(site_path: Path, block: Mapping[str, Any]) -> dict[str, Any]:
    """The reply for a site's ``plugins.otg`` block: no files, and the block's schema."""
    return {"format": 1, "files": [], "block_schema": OtgSiteSettings.model_json_schema()}
