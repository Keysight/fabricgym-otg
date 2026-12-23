default:
    @just --list

# Install dev dependencies
setup:
    uv sync

# Resolve FabricGym from ../fabricgym (sibling, editable) so local edits to it
# take effect immediately. The commit hooks keep this out of every commit.
dev-link:
    python3 scripts/_toggle_source.py dev
    uv sync

# Back to the committed form: FabricGym from PyPI.
unlink:
    python3 scripts/_toggle_source.py release
    uv sync

# Ruff lint
lint *args='':
    uv run ruff check fabricgym_otg/ tests/ scripts/ {{ args }}

# Ruff lint with autofix
lint-fix:
    uv run ruff check --fix fabricgym_otg/ tests/ scripts/

# Ruff format
fmt:
    uv run ruff format fabricgym_otg/ tests/ scripts/

# Ruff format check (no writes)
fmt-check:
    uv run ruff format --check fabricgym_otg/ tests/ scripts/

# Type-check with mypy.
typecheck:
    uv run mypy fabricgym_otg scripts

# Unit tests
test *args='':
    uv run pytest tests/ --cov=fabricgym_otg --cov-branch --cov-report=term-missing:skip-covered --cov-fail-under=90 {{ args }}

# Lint + format-check + typecheck + tests
check: lint fmt-check typecheck test

# Rewrite the usage guide's valid values (collectives, speeds, FEC modes)
# from the installed snappi, labelled with its version.
docs-values:
    uv run python scripts/snappi_values.py

# Pin one snappi build exactly.
snappi-pin version:
    uv lock --upgrade-package 'snappi=={{ version }}'
    uv sync
    uv run python -c "import importlib.metadata as m; v = m.version('snappi'); assert v == '{{ version }}', v; print(v)"
