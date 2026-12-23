# fabricgym-otg

Open Traffic Generator (OTG) workloads and response model for
[FabricGym](../fabricgym). The plugin speaks only OTG, through `snappi`.

The `otg.ccl_size_sweep` methodology runs a collective size sweep from an
experiment. The site file's `plugins.otg` block holds only the server's
`location` and `transport`; everything else is a `ccl` run flag.

## Install

    pip install fabricgym-otg

A `snappi` build carrying the OTG collective-communications models is
required: 1.70.0 or later.
Pin an exact build with `just snappi-pin <version>`.
The usage guide lists the collectives, speeds and FEC modes of one build;
`just docs-values` rewrites that list from the installed snappi.

## Development

The plugin resolves FabricGym from a sibling checkout (`../fabricgym`,
editable). Clone both side by side, then:

    just setup
    pre-commit install --hook-type pre-commit --hook-type post-commit --hook-type pre-push

Recipes: `just lint`, `just lint-fix`, `just fmt`, `just fmt-check`,
`just typecheck`, `just test`, `just check` (all of the above),
`just snappi-pin <version>`.

Run tests with `env -u FORCE_COLOR just test` if your shell forces colour.

## Documentation

The docs bundle lives in `fabricgym_otg/docs/` and is mounted by the
FabricGym docs site through the `fabricgym.docs` entry point.
