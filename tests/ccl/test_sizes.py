import pytest
import structlog
from structlog.testing import capture_logs

from fabricgym_otg.ccl._sizes import parse_data_size, parse_sizes

assert structlog


def test_range():
    assert parse_sizes("128MB..512MB:2") == [134217728, 268435456, 536870912]


def test_range_default_step_and_end_not_reached():
    assert parse_sizes("1MB..5MB") == [1 << 20, 2 << 20, 4 << 20]


def test_range_step_four():
    assert parse_sizes("1MB..16MB:4") == [1 << 20, 4 << 20, 16 << 20]


def test_list_and_single():
    assert parse_sizes("512MB,1GB") == [536870912, 1073741824]
    assert parse_sizes("2GB") == [2147483648]


def test_unit_grammar():
    assert parse_data_size(" 1k ") == 1024
    assert parse_data_size("2TB") == 2 * 1024**4
    assert parse_data_size("7B") == 7
    assert parse_data_size("1024") == 1024


@pytest.mark.parametrize("text", ["1GB..512MB", "0..1GB", "1MB..1GB:1"])
def test_rejects_bad_ranges(text):
    with pytest.raises(ValueError, match=text.replace(".", r"\.")):
        parse_sizes(text)


def test_non_ascending_list_warns():
    with capture_logs() as logs:
        assert parse_sizes("1GB,512MB") == [1 << 30, 512 << 20]
    assert [e["event"] for e in logs] == ["otg_ccl_sizes_not_ascending"]


def test_ascending_list_does_not_warn():
    with capture_logs() as logs:
        parse_sizes("512MB,1GB")
    assert logs == []
