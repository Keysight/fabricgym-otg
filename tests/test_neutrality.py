import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BANNED = re.compile(
    r"\b(keysight|dse|kccb|aresone|ixia|kaidcb)\b",
    re.I,
)
# The repository's own address, in pyproject.toml's [project.urls], names its owner.
OWN_URL = re.compile(
    r'^(Homepage|Repository|Issues) = "https://github\.com/Keysight/fabricgym-otg[/"]'
)
SCANNED = ["fabricgym_otg", "tests", "README.md", "pyproject.toml", "justfile"]


def _files():
    for entry in SCANNED:
        p = ROOT / entry
        yield from (
            [p]
            if p.is_file()
            else (
                f
                for f in p.rglob("*")
                if f.is_file() and f.suffix in {".py", ".md", ".toml", ".json", ".csv", ""}
            )
        )


def test_no_vendor_or_internal_terms():
    hits = [
        f"{f.relative_to(ROOT)}:{n}: {line.strip()}"
        for f in _files()
        if f.name != "test_neutrality.py"
        for n, line in enumerate(f.read_text(errors="ignore").splitlines(), 1)
        if BANNED.search(line) and not OWN_URL.match(line)
    ]
    assert hits == []
