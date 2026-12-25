"""Opt-in standalone provenance chains for cborld-ex's six-byte wire format.

The caller supplies t and the hardened flag out of band. The optional digest
is an unkeyed checksum and does not authenticate the sender. This module is
independent of the absolute-timestamp entries in cbor_ld_ex.security.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
from struct import Struct


_HEADER = Struct(">IB")
_ENTRY = Struct(">BBBBH")
_DIGEST_SIZE = 8


@dataclass(frozen=True)
class CompactEntry:
    """precision_mode describes the source. Stored opinions always use Q8."""

    origin_tier: int
    operator_id: int
    precision_mode: int
    b_q: int
    d_q: int
    a_q: int
    time_offset: int  # seconds from base_timestamp


@dataclass(frozen=True)
class CompactChain:
    base_timestamp: int
    entries: tuple[CompactEntry, ...]
    syndromes: bytes
    digest: bytes | None


def _check(name: str, value: int, maximum: int, minimum: int = 0) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer in {minimum}..{maximum}")


def _validate(entry: CompactEntry) -> None:
    if not isinstance(entry, CompactEntry):
        raise ValueError("Expected a CompactEntry")
    _check("origin_tier", entry.origin_tier, 2)
    _check("operator_id", entry.operator_id, 15)
    _check("precision_mode", entry.precision_mode, 2)
    _check("b_q", entry.b_q, 255)
    _check("d_q", entry.d_q, 255)
    _check("a_q", entry.a_q, 255)
    _check("time_offset", entry.time_offset, 65535)
    if entry.b_q + entry.d_q > 255:
        raise ValueError("Compact opinion requires b_q + d_q <= 255")


def encode_compact_entry(entry: CompactEntry) -> bytes:
    """Encode one compact entry without an absolute timestamp or digest."""
    _validate(entry)
    flags = entry.origin_tier << 6 | entry.operator_id << 2 | entry.precision_mode
    return _ENTRY.pack(flags, entry.b_q, entry.d_q, entry.a_q, entry.time_offset)


def decode_compact_entry(data: bytes) -> CompactEntry:
    """Decode exactly one compact entry and reject reserved field values."""
    if not isinstance(data, (bytes, bytearray)) or len(data) != _ENTRY.size:
        raise ValueError("Expected exactly six bytes for a compact entry")
    flags, b, d, a, offset = _ENTRY.unpack(data)
    entry = CompactEntry(flags >> 6, (flags >> 2) & 15, flags & 3, b, d, a, offset)
    _validate(entry)
    return entry


def _crc8(entry: bytes) -> int:
    crc = 0
    for byte in entry:
        crc ^= byte
        for _ in range(8):
            crc = (crc << 1) ^ (0x107 if crc & 0x80 else 0)
    return crc


def _multiply(a: int, b: int) -> int:
    """GF(256) product with the Rust wire polynomial 0x11b."""
    result = 0
    while b:
        if b & 1:
            result ^= a
        a = (a << 1) ^ (0x11B if a & 0x80 else 0)
        b >>= 1
    return result


def _syndromes(entries: list[bytes], t: int) -> bytes:
    # Evaluate sum_i CRC8(entry_i) * x**i at x = 3**k for k = 0..2t-1.
    coefficients = [_crc8(entry) for entry in reversed(entries)]
    result = bytearray()
    x = 1
    for _ in range(2 * t):
        value = 0
        for coefficient in coefficients:
            value = _multiply(value, x) ^ coefficient
        result.append(value)
        x = _multiply(x, 3)
    return bytes(result)


def _check_format(t: int, hardened: bool) -> None:
    _check("t", t, 7, 1)
    if type(hardened) is not bool:
        raise ValueError("hardened must be a boolean")


def _digest(payload: bytes) -> bytes:
    return sha256(payload).digest()[:_DIGEST_SIZE]


def encode_compact_chain(
    base_timestamp: int, entries: Iterable[CompactEntry], t: int, *, hardened: bool
) -> bytes:
    """Encode a structural chain, appending the eight-byte digest if requested."""
    _check_format(t, hardened)
    _check("base_timestamp", base_timestamp, 0xFFFFFFFF)
    raw = []
    for entry in entries:
        if len(raw) == 255:
            raise ValueError("Compact chains have at most 255 entries")
        raw.append(encode_compact_entry(entry))
    payload = _HEADER.pack(base_timestamp, len(raw)) + b"".join(raw) + _syndromes(raw, t)
    return payload + _digest(payload) if hardened else payload


def decode_compact_chain(
    data: bytes, t: int, *, hardened: bool, verify: bool = True
) -> CompactChain:
    """Parse one exact-length chain. verify=False skips only checksum checks."""
    _check_format(t, hardened)
    if type(verify) is not bool:
        raise ValueError("verify must be a boolean")
    if not isinstance(data, (bytes, bytearray)) or len(data) < _HEADER.size:
        raise ValueError("Expected a compact chain header")
    base, count = _HEADER.unpack_from(data)
    end = _HEADER.size + count * _ENTRY.size
    size = end + 2 * t
    if len(data) != size + (_DIGEST_SIZE if hardened else 0):
        raise ValueError("Incorrect compact chain length")
    data = bytes(data)
    raw = [data[i:i + _ENTRY.size] for i in range(_HEADER.size, end, _ENTRY.size)]
    entries = tuple(map(decode_compact_entry, raw))
    syndromes = data[end:size]
    digest = data[size:] if hardened else None
    if verify:
        if digest is not None and not compare_digest(digest, _digest(data[:size])):
            raise ValueError("Compact chain digest mismatch")
        if syndromes != _syndromes(raw, t):
            raise ValueError("Compact chain syndrome mismatch")
    return CompactChain(base, entries, syndromes, digest)
