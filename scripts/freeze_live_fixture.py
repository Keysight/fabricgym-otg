"""Freeze a recorded live ccl run into a small, scrubbed test fixture.

    uv run python scripts/freeze_live_fixture.py RUN_DIR OUT_DIR \
        --keep-sizes-mb 32,128,512 --max-qp-rows 200 \
        --replace lab-host.example.net=chassis.example --replace my-lab-topology=live-fabric

Copies RUN_DIR's manifest.json and its otg.ccl CSVs into OUT_DIR, keeping only
the listed data sizes (matched to the nearest whole MiB, since servers round
sizes up) in every table and in the manifest's ``metrics``. Every
``--replace OLD=NEW`` pair is applied as a plain text substitution to the
manifest and every CSV, which is how host names, addresses and lab names are
scrubbed; the lab-specific values stay on the command line, out of the repo.
Paths into the recording host and the topology artifact are dropped, since
neither is copied.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import pandas as pd

_MIB = 2**20


def _kept(size_bytes: float, keep_mb: set[int]) -> bool:
    return round(size_bytes / _MIB) in keep_mb


def _scrub(text: str, replacements: list[tuple[str, str]]) -> str:
    for old, new in replacements:
        text = text.replace(old, new)
    return text


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--keep-sizes-mb", required=True)
    parser.add_argument("--max-qp-rows", type=int, default=200)
    parser.add_argument("--replace", action="append", default=[], metavar="OLD=NEW")
    args = parser.parse_args()

    keep_mb = {int(s) for s in args.keep_sizes_mb.split(",")}
    replacements = [tuple(r.split("=", 1)) for r in args.replace]
    manifest = json.loads((args.run_dir / "manifest.json").read_text())

    if args.out_dir.exists():
        shutil.rmtree(args.out_dir)
    (args.out_dir / "artifacts").mkdir(parents=True)

    for trial in manifest["artifacts"]["plugins"]["otg.ccl"]["trials"]:
        for table, rel in trial["files"].items():
            frame = pd.read_csv(args.run_dir / rel, dtype=str, keep_default_na=False)
            if "data_size_bytes" in frame.columns:
                frame = frame[[_kept(float(v), keep_mb) for v in frame["data_size_bytes"]]]
            if table == "qpairs":
                frame = frame.head(args.max_qp_rows)
            csv = frame.to_csv(index=False)
            (args.out_dir / rel).write_text(_scrub(csv, replacements))

    metrics = manifest.get("metrics") or {}
    rows = metrics.get("sweep_results") or []
    metrics["sweep_results"] = [r for r in rows if _kept(r["message_size_mb"] * _MIB, keep_mb)]
    samples = [s for r in metrics["sweep_results"] for s in r.get("jct_samples", [])]
    if "fct_samples" in metrics:
        metrics["fct_samples"] = samples

    manifest.get("artifacts", {}).pop("timeseries_parquet", None)
    manifest.get("topology", {}).pop("topology_artifact", None)
    manifest.get("topology", {}).pop("node_map", None)

    text = json.dumps(manifest, indent=2) + "\n"
    (args.out_dir / "manifest.json").write_text(_scrub(text, replacements))


if __name__ == "__main__":
    main()
