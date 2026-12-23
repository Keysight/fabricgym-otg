"""The usage guide's valid-values section: rendered from one snappi's values
and spliced between its markers. Which values a snappi accepts is not tested
here: the guide describes one build, and a later one may accept more."""

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "snappi_values.py"
_spec = importlib.util.spec_from_file_location("snappi_values", _SCRIPT)
assert _spec and _spec.loader
snappi_values = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(snappi_values)


def test_the_section_names_its_snappi_version_in_a_chip():
    section = snappi_values.render("9.9.9+1", {"--collective": ["a_ring", "b_tree"]})
    assert section.startswith("## Valid values [snappi 9.9.9+1]{.chip} {#values}\n")
    assert "| `--collective` | `a_ring`, `b_tree` |" in section
    assert "A later snappi may accept\nmore" in section


def test_splicing_replaces_only_the_block_between_the_markers():
    text = f"before\n{snappi_values.START}\nold\n{snappi_values.END}\nafter\n"
    out = snappi_values.splice(text, "new\n")
    assert out == f"before\n{snappi_values.START}\n\nnew\n\n{snappi_values.END}\nafter\n"
    assert snappi_values.splice(out, "new\n") == out


def test_splicing_without_markers_refuses():
    with pytest.raises(SystemExit, match="markers are missing"):
        snappi_values.splice("no markers here\n", "new\n")


def test_the_usage_guide_carries_the_markers_and_a_section():
    text = snappi_values.USAGE.read_text()
    assert snappi_values.START in text and snappi_values.END in text
    assert "## Valid values [snappi " in text


def test_the_generated_region_holds_only_the_valid_values_section():
    """`just docs-values` rewrites everything between the markers; hand-written
    sections there (the site block) would be deleted."""
    text = snappi_values.USAGE.read_text()
    region = text.split(snappi_values.START, 1)[1].split(snappi_values.END, 1)[0]
    assert region.strip().startswith("## Valid values [snappi ")
    assert region.strip().count("\n## ") == 0
    before = text.split(snappi_values.START, 1)[0]
    assert "## The site block" in before
    assert "`otg_location`" in before and "`otg_transport`" in before
