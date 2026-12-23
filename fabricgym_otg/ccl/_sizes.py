"""Data-size grammar, shared with other FabricGym collective workloads so recipes read the same."""

import re

import structlog

_log = structlog.get_logger()

_RANGE = re.compile(r"^(?P<start>[^.]+)\.\.(?P<end>[^:]+)(?::(?P<step>.+))?$")


def parse_data_size(text: str) -> int:
    """Translate '128MB' / '2GB' / '1024' style strings into a byte count."""
    s = text.strip().upper()
    for suffix, factor in (
        ("KB", 1024),
        ("MB", 1024**2),
        ("GB", 1024**3),
        ("TB", 1024**4),
        ("K", 1024),
        ("M", 1024**2),
        ("G", 1024**3),
        ("T", 1024**4),
        ("B", 1),
    ):
        if s.endswith(suffix):
            return int(s.removesuffix(suffix)) * factor
    return int(s)


def _parse_range(text: str, match: re.Match[str]) -> list[int]:
    try:
        start = parse_data_size(match["start"])
        end = parse_data_size(match["end"])
        step = int(match["step"]) if match["step"] is not None else 2
    except ValueError as exc:
        raise ValueError(f"invalid size range {text!r}: {exc}") from exc
    if step < 2:
        raise ValueError(f"invalid size range {text!r}: step={step} must be >= 2")
    if start <= 0:
        raise ValueError(f"invalid size range {text!r}: start={start} must be > 0")
    if end < start:
        raise ValueError(f"invalid size range {text!r}: end={end} must be >= start={start}")
    out: list[int] = []
    current = start
    while current <= end:
        out.append(current)
        current *= step
    return out


def parse_sizes(text: str) -> list[int]:
    """Parse '512MB', '512MB,1GB' or 'START..END[:STEP]' into byte sizes."""
    stripped = text.strip()
    match = _RANGE.match(stripped)
    if match:
        return _parse_range(text, match)
    try:
        sizes = [parse_data_size(part) for part in stripped.split(",")]
    except ValueError as exc:
        raise ValueError(f"invalid sizes {text!r}: {exc}") from exc
    if sizes != sorted(sizes):
        _log.warning("otg_ccl_sizes_not_ascending", sizes=sizes)
    return sizes
