"""Python host-type and framing checks beyond the shared interop fixtures."""
from collections import UserList, deque
from dataclasses import replace
from enum import IntEnum
import math

import cbor2
import pytest

from cbor_ld_ex import annotations, codec

BASE = annotations.decode_annotation(b"\x00")
TERM = codec.ANNOTATION_TERM_ID


def message(payload, **fields):
    return cbor2.dumps({**fields, TERM: cbor2.CBORTag(60100, payload)})


@pytest.mark.parametrize("mapping", [{"x": True}, {"x": 5.0}, {"x": "5"}, {5: 1}])
def test_registry_requires_text_to_integer_maps(mapping):
    with pytest.raises(ValueError):
        codec.ContextRegistry(mapping)
    with pytest.raises(ValueError):
        codec.ContextRegistry({}, mapping)


def test_registry_preserves_integer_subclasses_and_large_integers():
    class Code(IntEnum):
        NAME = 1

    registry = codec.ContextRegistry({"x": Code.NAME}, {"v": 1 << 100})
    doc = {"x": "v"}
    assert registry.decompress(registry.compress(doc)) == doc
    assert codec.decode(codec.encode(doc, BASE, registry), registry) == (doc, BASE)


@pytest.mark.parametrize("container", [deque, UserList])
def test_preferred_float_subclass_in_sequences(container):
    class Reading(float):
        pass

    assert codec.encode_preferred({"x": container([Reading(1.5)])}, BASE) == (
        codec.encode_preferred({"x": [1.5]}, BASE)
    )
    with pytest.raises(ValueError, match="NaN"):
        codec.encode_preferred({"x": container([Reading("nan")])}, BASE)


@pytest.mark.parametrize("wrap", [lambda x: x, lambda x: (x,), lambda x: cbor2.CBORTag(1000, x)])
def test_nan_keys_do_not_bypass_duplicate_check(wrap):
    fields = {"nested": [{wrap(float("nan")): 1, wrap(float("nan")): 2}]}
    with pytest.raises(ValueError):
        codec.encode(fields, BASE)
    with pytest.raises((ValueError, cbor2.CBORDecodeError)):
        codec.decode(message(b"\x00", **fields))
    # Default NaN values retain the legacy behavior.
    doc, _ = codec.decode(codec.encode({"reading": math.nan}, BASE))
    assert math.isnan(doc["reading"])


def test_document_and_tag_expect_one_item():
    with pytest.raises(ValueError, match="Trailing"):
        codec.decode(message(b"\x00") + b"\x00")
    with pytest.raises(ValueError, match="Trailing"):
        annotations.strip_cbor_tag(annotations.wrap_cbor_tag(b"\x00") + b"\x00")


@pytest.mark.parametrize("payload", [
    b"\x04\x01", b"\x05\x01", b"\x06\x01", b"\x07\x01",  # opinions
    b"\x00\x87",  # partial temporal block from the companion regression
    b"\x00\x48",  # incomplete expiry trigger
    b"\x00\x40",  # trigger flag with no entries
])
def test_incomplete_annotation_is_a_value_error(payload):
    with pytest.raises(ValueError):
        codec.decode(message(payload))


def test_annotation_opinion_must_agree_with_flag():
    with pytest.raises(ValueError):
        codec.encode({}, replace(BASE, opinion=(0, 0, 255, 0)))
    with pytest.raises(ValueError):
        codec.encode({}, replace(BASE, header=replace(BASE.header, has_opinion=True)))
