"""The params carrier: a passthrough over the snappi ``Config`` dict shape."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class CclParams(BaseModel):
    """Workload params; ``config`` is merged over the derived snappi config."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    config: dict[str, Any] = Field(default_factory=dict)
