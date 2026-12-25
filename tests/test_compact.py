"""The compact format is selected explicitly, independent of legacy entries."""
from dataclasses import replace

import pytest

from cbor_ld_ex.compact import (
    CompactChain,
    CompactEntry,
    decode_compact_chain,
    decode_compact_entry,
    encode_compact_chain,
    encode_compact_entry,
)


ENTRIES = (
    CompactEntry(0, 0, 0, 217, 13, 128, 0),
    CompactEntry(1, 4, 0, 200, 30, 128, 60),
    CompactEntry(2, 15, 2, 180, 40, 128, 65535),
)


@pytest.mark.parametrize("hardened", [False, True])
@pytest.mark.parametrize("n,t,checks,digest", [
    # Rust cborld-ex 9e664e9, encode_provenance_chain and encode_hardened_chain.
    (0, 1, "0000", "51d93f6a778776e2"),
    (3, 2, "be5032e8", "d6a5f9733d7a27e8"),
    (3, 7, "be5032e80acab5808d9ba4f451bf", "4e597e46eb2e70fe"),
    (255, 7, "be00000000000000000000000000", "7844e92dae3a7116"),
])
def test_rust_chains(hardened, n, t, checks, digest):
    entries = ENTRIES * (n // 3)
    payload = bytes.fromhex("12345678") + bytes([n])
    payload += bytes.fromhex("00d90d800000 50c81e80003c beb42880ffff") * (n // 3)
    payload += bytes.fromhex(checks)
    suffix = bytes.fromhex(digest) if hardened else None
    wire = payload + (suffix or b"")
    assert encode_compact_chain(0x12345678, iter(entries), t, hardened=hardened) == wire
    assert decode_compact_chain(wire, t, hardened=hardened) == CompactChain(
        0x12345678, entries, bytes.fromhex(checks), suffix
    )


def test_entry_boundaries_and_source_precision():
    for tier in range(3):
        for op in range(16):
            for precision in range(3):
                entry = CompactEntry(tier, op, precision, 255, 0, 255, 65535)
                wire = bytes([64 * tier + 4 * op + precision, 255, 0, 255, 255, 255])
                assert encode_compact_entry(entry) == wire
                assert decode_compact_entry(wire) == entry


@pytest.mark.parametrize("field,bad", [
    ("origin_tier", 3), ("origin_tier", -1), ("operator_id", 16),
    ("precision_mode", 3), ("precision_mode", True), ("b_q", -1),
    ("b_q", 243), ("d_q", 256), ("a_q", 1.0), ("time_offset", 65536),
])
def test_invalid_entry_fields(field, bad):
    with pytest.raises(ValueError):
        encode_compact_entry(replace(ENTRIES[0], **{field: bad}))


@pytest.mark.parametrize("bad", ["c00000000000", "030000000000", "00ff01000000"])
def test_invalid_entries_rejected_even_without_verification(bad):
    wire = bytes.fromhex("0000000001" + bad + "0000")
    with pytest.raises(ValueError):
        decode_compact_chain(wire, 1, hardened=False, verify=False)


@pytest.mark.parametrize("t", [0, 8, True, 2.0])
def test_invalid_t(t):
    with pytest.raises(ValueError):
        encode_compact_chain(0, (), t, hardened=False)
    with pytest.raises(ValueError):
        decode_compact_chain(bytes(5), t, hardened=False)


def test_chain_boundaries():
    assert encode_compact_chain(0xFFFFFFFF, (), 1, hardened=False) == bytes.fromhex(
        "ffffffff000000"
    )
    for value in [-1, 1 << 32, True]:
        with pytest.raises(ValueError):
            encode_compact_chain(value, (), 1, hardened=False)
    with pytest.raises(ValueError):
        encode_compact_chain(0, [ENTRIES[0]] * 256, 1, hardened=False)
    with pytest.raises(ValueError):
        encode_compact_chain(0, (), 1, hardened=1)


@pytest.mark.parametrize("hardened", [False, True])
def test_exact_size_and_format(hardened):
    wire = encode_compact_chain(0, ENTRIES, 1, hardened=hardened)
    for bad in [b"", wire[:4], wire[:-1], wire + b"\x00", wire[:4] + b"\x05" + wire[5:]]:
        with pytest.raises(ValueError):
            decode_compact_chain(bad, 1, hardened=hardened, verify=False)
    with pytest.raises(ValueError):
        decode_compact_chain(wire, 1, hardened=not hardened, verify=False)
    with pytest.raises(ValueError):
        decode_compact_chain(wire, 2, hardened=hardened, verify=False)
    for size in [5, 7, 16, 24]:
        with pytest.raises(ValueError):
            decode_compact_entry(bytes(size))


@pytest.mark.parametrize("hardened,i,reason", [
    (False, 10, "syndrome"), (False, -1, "syndrome"),
    (True, 0, "digest"), (True, -1, "digest"),
])
def test_checksum_verification(hardened, i, reason):
    wire = bytearray(encode_compact_chain(0, ENTRIES, 2, hardened=hardened))
    wire[i] ^= 1
    with pytest.raises(ValueError, match=reason):
        decode_compact_chain(wire, 2, hardened=hardened)
    assert len(decode_compact_chain(wire, 2, hardened=hardened, verify=False).entries) == 3
