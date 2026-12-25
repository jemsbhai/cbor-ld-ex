"""Wire fixtures shared byte-for-byte with cborld-ex/tests."""
from pathlib import Path

import cbor2
import pytest

from cbor_ld_ex.annotations import strip_cbor_tag
from cbor_ld_ex.codec import ContextRegistry, decode, encode

REGISTRY = ContextRegistry({"x": 5, "neg": -1, "yes": 1}, {"code": 0, "v": -2})
ROWS = [
    line.split("\t")
    for line in Path(__file__).with_name("rfc8949-map-keys.tsv").read_text().splitlines()
    if line and not line.startswith("#")
]


@pytest.mark.parametrize("name,reg,wire,expect,target", ROWS, ids=[r[0] for r in ROWS])
def test_map_keys(name, reg, wire, expect, target):
    data = bytes.fromhex(wire)
    registry = {"-": None, "r": REGISTRY}[reg]
    if expect == "ok":
        doc, annotation = decode(data, registry)
        # Omit the registry to expose the actual expanded keys and values.
        assert encode(doc, annotation) == bytes.fromhex(target)
    else:
        assert expect in {"duplicate", "invalid"}
        pattern = "(?i)duplicate" if expect == "duplicate" else None
        with pytest.raises((ValueError, cbor2.CBORDecodeError), match=pattern):
            decode(data, registry)


def test_encoder_rejects_collisions():
    _, annotation = decode(bytes.fromhex("a119eac4d9eac44100"))
    with pytest.raises(ValueError, match="reserved"):
        encode({60100: 0}, annotation)
    with pytest.raises(ValueError, match="Duplicate"):
        encode({"x": 1, 5: 2}, annotation, REGISTRY)


def test_standalone_annotation_requires_bytes():
    assert strip_cbor_tag(bytes.fromhex("d9eac44100")) == b"\0"
    with pytest.raises(ValueError, match="byte string"):
        strip_cbor_tag(bytes.fromhex("d9eac48100"))


def test_encoder_checks_explicit_bignum_keys_at_each_depth():
    _, annotation = decode(bytes.fromhex("a119eac4d9eac44100"))
    reserved = cbor2.CBORTag(2, bytes.fromhex("00eac4"))
    negative = cbor2.CBORTag(3, b"")
    with pytest.raises(ValueError, match="Duplicate"):
        encode({reserved: 0}, annotation)
    with pytest.raises(ValueError, match="Duplicate"):
        encode({"x": [{negative: 0, -1: 1}]}, annotation)
    assert encode({negative: 1}, annotation) == encode({-1: 1}, annotation)
    with pytest.raises(ValueError, match="Duplicate"):
        encode({(negative,): 1, (-1,): 2}, annotation)
    with pytest.raises(ValueError, match="byte string"):
        encode({5: cbor2.CBORTag(3, "foo")}, annotation)
    big = cbor2.CBORTag(2, b"\x01" + bytes(17))
    assert encode({big: 0}, annotation) == encode({1 << 136: 0}, annotation)
