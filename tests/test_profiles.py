"""Frozen default wires and explicit interoperability profiles."""
from pathlib import Path

import cbor2
import pytest

from cbor_ld_ex import annotations, codec
from .interop.profiles import CHECKS


def cases():
    for kind, file, count in (("float", "float-width", 28), ("chain", "provenance", 24),
                              ("reject", "provenance-invalid", 12)):
        path = Path(__file__).parent / "interop" / (file + ".tsv")
        rows = [s.split("\t") for s in path.read_text().splitlines() if not s.startswith("#")]
        assert len(rows) == count
        for row in rows:
            yield pytest.param(kind, row, id=row[0])


@pytest.mark.parametrize("kind,row", list(cases()))
def test_profiles(kind, row):
    CHECKS[kind](row, None)


def test_nested_registry_and_opaque_float32_annotation():
    class Measurement(float):
        pass

    ann = annotations.decode_annotation(bytes.fromhex("063f59999a3d4ccccd3f000000"))
    registry = codec.ContextRegistry({"reading": 10})
    fields = {"zz": [Measurement(1.5), {"k": -0.0}], "reading": 65536.0,
              "a": cbor2.CBORTag(60001, Measurement(1.5))}
    wire = codec.encode_preferred(fields, ann, registry)
    assert wire.hex() == ("a4627a7a82f93e00a1616bf980000afa478000006161d9ea61f93e00"
                          "19eac4d9eac44d063f59999a3d4ccccd3f000000")
    doc, recovered = codec.decode(wire, registry)
    assert codec.encode_preferred(doc, recovered, registry) == wire
    fields["a"] = cbor2.CBORTag(60001, (Measurement("nan"),))
    with pytest.raises(ValueError, match="NaN"):
        codec.encode_preferred(fields, ann, registry)


def test_existing_header_enums_work_in_both_formats():
    from cbor_ld_ex import compact, linked, security
    from cbor_ld_ex.headers import OperatorId, PrecisionMode

    entry = security.ProvenanceEntry(1, OperatorId.TRUST_DISCOUNT, PrecisionMode.BITS_8,
                                     100, 20, 128, 0, bytes(8))
    assert linked.encode_block([entry], audit_grade=False) == security.encode_provenance_block([entry])
    item = compact.CompactEntry(1, OperatorId.TRUST_DISCOUNT, PrecisionMode.BITS_16,
                                100, 20, 128, 0)
    assert compact.encode_compact_entry(item) == bytes.fromhex("496414800000")
