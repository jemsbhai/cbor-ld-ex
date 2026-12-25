"""Reconstructed November wire cases. See tests/interop/README.md."""
import pytest

from .interop.python_cases import rows, verify


CASES = rows()


@pytest.mark.parametrize("row", CASES, ids=[case[0] for case in CASES])
def test_interoperability(row):
    verify(row)
