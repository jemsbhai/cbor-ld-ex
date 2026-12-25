"""Strict standalone linked provenance compatible with cborld_ex::security::linked.

The caller chooses a single grade for the chain. Encoding and decoding preserve
links as supplied. Use link_entries for creation and verify_chain to check the
origin and subsequent links. Each link covers the preceding fixed-width entry,
including its correction flag. The count and correction trailer are separate.
"""

from collections.abc import Iterable
from dataclasses import replace
from itertools import islice

from . import security
from .security import ProvenanceEntry


def _size(audit_grade: bool) -> int:
    if type(audit_grade) is not bool:
        raise ValueError("audit_grade must be a boolean")
    return security.AUDIT_ENTRY_SIZE if audit_grade else security.PROVENANCE_ENTRY_SIZE


def _check(name: str, value: int, maximum: int) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= maximum:
        raise ValueError(f"{name} must be an integer in 0..{maximum}")


def _checked(
    entries: Iterable[ProvenanceEntry], audit_grade: bool, *,
    raw: bool = False, creating: bool = False,
) -> list[ProvenanceEntry]:
    # Validate before legacy encoding can mask an invalid field or truncate a link.
    width = _size(audit_grade) - 8
    rows = list(islice(entries, 256))
    _check("count", len(rows), 255)
    for entry in rows:
        if not isinstance(entry, ProvenanceEntry):
            raise ValueError("Expected a ProvenanceEntry")
        _check("origin_tier", entry.origin_tier, 2)
        _check("operator_id", entry.operator_id, 15)
        _check("precision_mode", entry.precision_mode, 0)
        _check("b_q", entry.b_q, 255)
        _check("d_q", entry.d_q, 255)
        _check("a_q", entry.a_q, 255)
        _check("timestamp", entry.timestamp, 0xFFFFFFFF)
        if entry.b_q + entry.d_q > 255:
            raise ValueError("Linked opinion requires b_q + d_q <= 255")
        if type(entry.has_correction) is not bool:
            raise ValueError("has_correction must be a boolean")
        bits = (entry.c_b, entry.c_d, entry.c_a)
        if any(type(bit) not in (int, bool) or bit not in (0, 1) for bit in bits):
            raise ValueError("Expected three correction bits")
        if any(bits) and (raw or not entry.has_correction):
            raise ValueError("Nonzero corrections require a block and has_correction")
        link = entry.prev_digest
        if not isinstance(link, bytes) or (len(link) != width and not (creating and not link)):
            raise ValueError(f"Expected a {width}-byte prev_digest")
    return rows


def encode_chain(entries: Iterable[ProvenanceEntry], *, audit_grade: bool) -> bytes:
    """Concatenate raw entries, preserving flags but excluding any trailer."""
    rows = _checked(entries, audit_grade, raw=True)
    return security.encode_provenance_chain(rows, audit_grade=audit_grade)


def decode_chain(data: bytes, count: int, *, audit_grade: bool) -> list[ProvenanceEntry]:
    """Read exactly count fixed-width entries. Correction flags retain zero bits."""
    _check("count", count, 255)
    size = _size(audit_grade)
    if not isinstance(data, (bytes, bytearray)) or len(data) != count * size:
        raise ValueError("Incorrect linked chain length")
    rows = security.decode_provenance_chain(data, count, audit_grade=audit_grade)
    return _checked(rows, audit_grade, raw=True)


def encode_block(entries: Iterable[ProvenanceEntry], *, audit_grade: bool) -> bytes:
    """Encode a count, fixed-width entries and MSB-first correction triples."""
    rows = _checked(entries, audit_grade)
    return security.encode_provenance_block(rows, audit_grade=audit_grade)


def decode_block(data: bytes, *, audit_grade: bool) -> list[ProvenanceEntry]:
    """Read a complete linked block, requiring exact length and zero padding."""
    size = _size(audit_grade)
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError("Missing linked block count")
    end = 1 + data[0] * size
    if len(data) < end:
        raise ValueError("Truncated linked entries")
    bits = 3 * sum(flag & 1 for flag in data[1:end:size])
    if len(data) != end + (bits + 7) // 8:
        raise ValueError("Incorrect linked block length")
    padding = -bits % 8
    if padding and data[-1] & ((1 << padding) - 1):
        raise ValueError("Nonzero correction padding")
    rows = security.decode_provenance_block(data, audit_grade=audit_grade)
    return _checked(rows, audit_grade)


def link_entries(
    entries: Iterable[ProvenanceEntry], *, audit_grade: bool
) -> list[ProvenanceEntry]:
    """Create fresh linked entries. Empty link placeholders are accepted here."""
    rows = _checked(entries, audit_grade, creating=True)
    prev = bytes(_size(audit_grade) - 8)
    result = []
    for entry in rows:
        row = replace(entry, prev_digest=prev)
        result.append(row)
        wire = security.encode_provenance_entry(row, audit_grade=audit_grade)
        prev = security.compute_entry_digest(wire, audit_grade=audit_grade)
    return result


def verify_chain(entries: Iterable[ProvenanceEntry], *, audit_grade: bool) -> None:
    """Raise ValueError at the first inconsistent link, including the origin."""
    rows = _checked(entries, audit_grade)
    valid, index = security.verify_provenance_chain(rows, audit_grade=audit_grade)
    if not valid:
        raise ValueError(f"Incorrect provenance link at entry {index}")
