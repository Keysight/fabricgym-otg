"""The OTG server connection a site file's ``plugins.otg`` block carries."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

if TYPE_CHECKING:
    from fabricgym.fabric import DeployedTopology

# Settings that used to live in the block; each is a run flag now.
_MOVED = ("port_location", "speed", "fec_mode", "ethernet_mtu")


class OtgSiteSettings(BaseModel):
    """Where the OTG server is; every other setting is a run flag."""

    model_config = ConfigDict(extra="forbid")

    location: str = Field(
        description=(
            "OTG server address passed to snappi.api: 'host:port' for the default "
            "grpc transport, or 'https://host:port' with transport http."
        ),
    )
    transport: Literal["grpc", "http"] = Field(
        default="grpc", description="snappi transport to the OTG server. Default grpc."
    )

    @model_validator(mode="before")
    @classmethod
    def _reject_moved(cls, data: Any) -> Any:
        if isinstance(data, dict):
            for key in _MOVED:
                if key in data:
                    flag = key.replace("_", "-")
                    raise ValueError(
                        f"plugins.otg.{key} is a run setting now: pass --{flag} on the run "
                        "(or the methodology parameter) and remove it from the site file"
                    )
        return data


class OtgSiteError(ValueError):
    """The topology's ``plugins.otg`` block is missing or invalid."""


def site_settings(topology: DeployedTopology) -> OtgSiteSettings:
    """The validated ``plugins.otg`` block of a deployed topology.

    Raises ``OtgSiteError`` when the block is missing or invalid.
    """
    block = topology.plugins.get("otg")
    if not block:
        raise OtgSiteError(
            "plugins.otg.location is missing: the topology has no plugins.otg block, so "
            "there is no OTG server address. Add a plugins.otg block with a location "
            "(host:port) to the site file and rebuild the topology"
        )
    try:
        return OtgSiteSettings.model_validate(block)
    except ValidationError as exc:
        details = "; ".join(
            str(e["msg"]).removeprefix("Value error, ")
            if e["type"] == "value_error"
            else f"plugins.otg.{'.'.join(str(x) for x in e['loc'])}: {e['msg']}"
            for e in exc.errors()
        )
        raise OtgSiteError(details) from exc
