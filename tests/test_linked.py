"""Strict linked provenance wrappers and compatibility with the existing API."""

from dataclasses import replace

import pytest

from cbor_ld_ex import linked, security


SAMPLE = security.ProvenanceEntry(1, 2, 0, 200, 30, 128, 1710230400, bytes(8))


@pytest.mark.parametrize("audit,expected", [
    (False, "c166f8efac55069c"),
    (True, "cd9034421dc405fd0dadbbda6d5fff3e"),
])
def test_creation_and_explicit_verification(audit, expected):
    # Same three entries and expected links as the Rust linked module.
    rows = [replace(SAMPLE, timestamp=SAMPLE.timestamp + i, prev_digest=b"")
            for i in range(3)]
    rows[0] = replace(rows[0], has_correction=True, c_b=1, c_a=1)
    result = linked.link_entries(iter(rows), audit_grade=audit)
    assert all(row.prev_digest == b"" for row in rows)
    assert result[0].prev_digest == bytes(16 if audit else 8)
    assert result[1].prev_digest == bytes.fromhex(expected)
    block = linked.encode_block(result, audit_grade=audit)
    assert block == security.encode_provenance_block(result, audit_grade=audit)
    decoded = linked.decode_block(block, audit_grade=audit)
    assert decoded == result
    linked.verify_chain(decoded, audit_grade=audit)
    decoded[1].a_q = 64
    with pytest.raises(ValueError, match="entry 2"):
        linked.verify_chain(decoded, audit_grade=audit)
    decoded[0].prev_digest = b"\x01" * len(result[0].prev_digest)
    with pytest.raises(ValueError, match="entry 0"):
        linked.verify_chain(decoded, audit_grade=audit)


@pytest.mark.parametrize("audit,width", [(False, 8), (True, 16)])
def test_raw_chain_keeps_supplied_links_and_flags(audit, width):
    rows = [
        replace(SAMPLE, prev_digest=bytes(width), has_correction=True),
        replace(SAMPLE, prev_digest=b"Z" * width, timestamp=0xFFFFFFFF),
    ]
    data = linked.encode_chain(rows, audit_grade=audit)
    assert data == security.encode_provenance_chain(rows, audit_grade=audit)
    assert data[:8] == bytes.fromhex("49c81e8065f00b80")
    assert linked.decode_chain(data, 2, audit_grade=audit) == rows
    block = linked.encode_block(rows, audit_grade=audit)
    assert block == b"\x02" + data + b"\x00"
    assert linked.decode_block(block, audit_grade=audit) == rows
    with pytest.raises(ValueError, match="entry 1"):
        linked.verify_chain(rows, audit_grade=audit)
    with pytest.raises(ValueError):
        linked.decode_chain(data, 1, audit_grade=audit)
    with pytest.raises(ValueError):
        linked.decode_block(block, audit_grade=not audit)


@pytest.mark.parametrize("audit", [False, True])
def test_trailer_and_framing(audit):
    row = replace(SAMPLE, prev_digest=bytes(16 if audit else 8))
    rows = [
        replace(row, has_correction=True, c_b=1, c_a=1), row,
        replace(row, has_correction=True, c_d=1),
        replace(row, has_correction=True, c_b=1, c_d=1, c_a=1),
    ]
    with pytest.raises(ValueError, match="block"):
        linked.encode_chain(rows, audit_grade=audit)
    data = linked.encode_block(rows, audit_grade=audit)
    assert data.endswith(b"\xab\x80")
    assert linked.decode_block(data, audit_grade=audit) == rows
    for length in range(len(data)):
        with pytest.raises(ValueError):
            linked.decode_block(data[:length], audit_grade=audit)
    with pytest.raises(ValueError, match="padding"):
        linked.decode_block(data[:-1] + b"\x81", audit_grade=audit)
    with pytest.raises(ValueError):
        linked.decode_block(data + b"\x00", audit_grade=audit)


def test_count_boundaries():
    assert linked.encode_block([], audit_grade=False) == b"\0"
    assert linked.decode_block(b"\0", audit_grade=True) == []
    assert linked.decode_chain(b"", 0, audit_grade=True) == []
    linked.verify_chain([], audit_grade=True)
    with pytest.raises(ValueError):
        linked.decode_block(b"\0\0", audit_grade=False)
    rows = [replace(SAMPLE, has_correction=True, c_b=1, prev_digest=bytes(16))] * 255
    data = linked.encode_block(rows, audit_grade=True)
    assert len(data) == 1 + 24 * 255 + 96
    assert linked.decode_block(data, audit_grade=True) == rows
    for function in (linked.encode_block, linked.encode_chain, linked.link_entries,
                     linked.verify_chain):
        with pytest.raises(ValueError, match="count"):
            function([SAMPLE] * 256, audit_grade=False)
    for count in (-1, 256, 0.0, False):
        with pytest.raises(ValueError, match="count"):
            linked.decode_chain(b"", count, audit_grade=False)


@pytest.mark.parametrize("field,value", [
    ("origin_tier", 3), ("operator_id", 16), ("precision_mode", 1),
    ("precision_mode", 2), ("b_q", -1), ("d_q", 56), ("a_q", 256),
    ("timestamp", True), ("timestamp", 2**32), ("c_b", 1),
    ("has_correction", 1), ("c_a", 2), ("prev_digest", bytes(9)),
])
def test_invalid_input_before_legacy_encoding(field, value):
    row = replace(SAMPLE, **{field: value})
    for function in (linked.encode_block, linked.encode_chain, linked.link_entries,
                     linked.verify_chain):
        with pytest.raises(ValueError):
            function([row], audit_grade=False)


def test_grade_and_digest_width_are_explicit():
    with pytest.raises(ValueError):
        linked.encode_chain([], audit_grade=0)
    with pytest.raises(ValueError):
        linked.encode_block([replace(SAMPLE, prev_digest=b"")], audit_grade=False)
    with pytest.raises(ValueError):
        linked.link_entries([SAMPLE], audit_grade=True)


@pytest.mark.parametrize("index,value", [(0, 0x02), (0, 0xC0), (2, 56)])
def test_invalid_wire_fields(index, value):
    row = bytearray(linked.encode_chain([SAMPLE], audit_grade=False))
    row[index] = value
    with pytest.raises(ValueError):
        linked.decode_chain(row, 1, audit_grade=False)
    with pytest.raises(ValueError):
        linked.decode_block(b"\x01" + row, audit_grade=False)
