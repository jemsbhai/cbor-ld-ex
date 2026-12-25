"""
Full CBOR-LD-ex codec — encode/decode pipeline, bit-level compression analysis.

Ties Phases 1–3 together into a complete message format:
  encode: JSON-LD doc + Annotation → CBOR bytes
  decode: CBOR bytes → JSON-LD doc + Annotation
  payload_comparison: bit-level analysis across JSON-LD, CBOR-LD, CBOR-LD-ex
  annotation_information_bits: Shannon information content of annotations

Wire format (§5.3):
  CBOR map = {
    ...data fields (context-compressed to integer keys/values)...,
    ANNOTATION_TERM_ID: Tag(60100, annotation_bytes)
  }

  ANNOTATION_TERM_ID is a protocol-defined integer key (60100). It
  coincides numerically with the CBOR tag number as an implementation
  convenience; per §5.3 the term ID and the tag are distinct
  identifiers. Unregistered data fields may retain text keys.

Compression analysis (§11): information-theoretic bit-level efficiency.
The core metric is:

  bit_efficiency = Shannon_information_bits / wire_bits

CBOR-LD-ex achieves >70% bit efficiency for Tier 1 annotations and
>95% for Tier 2 headers, compared to ~2.5% for JSON-LD and ~7% for
standard CBOR-LD encoding of the same semantic content.
"""

from collections.abc import Mapping, Sequence
import json
import math
from typing import Optional

import cbor2

from cbor_ld_ex.annotations import (
    Annotation,
    CBOR_TAG_CBORLD_EX,
    _annotation_bytes,
    _load_one,
    encode_annotation,
    decode_annotation,
)
from cbor_ld_ex.headers import (
    Tier1Header,
    Tier2Header,
    Tier3Header,
    ComplianceStatus,
    OperatorId,
    PrecisionMode,
)
from cbor_ld_ex.opinions import dequantize_binomial
from cbor_ld_ex.security import (
    ProvenanceEntry,
    PROVENANCE_ENTRY_SIZE,
    AUDIT_ENTRY_SIZE,
)


# =====================================================================
# Protocol constants
# =====================================================================

# Wire-level integer key for the annotation block in the CBOR map.
# The annotation term ID coincides numerically
# with the CBOR tag number (60100) as an implementation convenience.
# Per §5.3 they are distinct identifiers with different assignment
# authorities; neither is derived from the other.
#
# CBOR encoding cost: 3 bytes (major type 0, additional info 25,
# 2-byte value). Compare to "@annotation" string: 12 bytes.
#
# Section 5.3 requires the Tag(60100) wrapper on the value because
# the tag identifies the byte-string payload independently of the key.
ANNOTATION_TERM_ID = 60100

# JSON-LD level key name — used only in JSON-LD text representations,
# never on the CBOR wire.
_ANNOTATION_JSONLD_KEY = "@annotation"


# =====================================================================
# Context Registry — CBOR-LD context compression (key + value)
# =====================================================================

class ContextRegistry:
    """Registry for compressing JSON-LD keys AND values to integer codes.

    Implements CBOR-LD context compression: maps known JSON-LD string
    keys to small integers (term compression) and known string values
    — IRIs, type names, unit labels — to integers (value compression).

    Only top-level keys and their immediate string values are compressed.
    Nested structures (dicts, lists) are left untouched.

    Args:
        key_map: Dict mapping JSON-LD string keys to integer codes.
        value_map: Optional dict mapping known string values to integer codes.

    Raises:
        ValueError: If entries do not map text to integers or codes collide.
    """

    def __init__(
        self,
        key_map: dict[str, int],
        value_map: Optional[dict[str, int]] = None,
    ) -> None:
        if value_map is None:
            value_map = {}

        # Validate no duplicate integer codes within each map
        for name, mapping in [("key_map", key_map), ("value_map", value_map)]:
            for term, code in mapping.items():
                if (not isinstance(term, str) or not isinstance(code, int)
                        or isinstance(code, bool)):
                    raise ValueError(f"{name} must map text to integer codes")
            codes = list(mapping.values())
            unique_codes = set(codes)
            if len(codes) != len(unique_codes):
                dupes = [c for c in unique_codes if codes.count(c) > 1]
                raise ValueError(
                    f"Duplicate integer codes in {name}: {dupes}"
                )

        # Validate no collisions ACROSS maps
        key_codes = set(key_map.values())
        val_codes = set(value_map.values())
        overlap = key_codes & val_codes
        if overlap:
            raise ValueError(
                f"Integer code collision between key_map and value_map: {overlap}"
            )

        # Validate no collision with the reserved annotation term ID
        all_codes = key_codes | val_codes
        if ANNOTATION_TERM_ID in all_codes:
            raise ValueError(
                f"Integer code {ANNOTATION_TERM_ID} is reserved for "
                f"the CBOR-LD-ex annotation term ID and cannot be "
                f"used in key_map or value_map."
            )

        self._key_to_int = {k: int(v) for k, v in key_map.items()}
        self._int_to_key: dict[int, str] = {v: k for k, v in key_map.items()}
        self._val_to_int = {k: int(v) for k, v in value_map.items()}
        self._int_to_val: dict[int, str] = {v: k for k, v in value_map.items()}

    def compress(self, doc: dict) -> dict:
        """Compress top-level keys and known string values to integers."""
        result = {}
        for key, value in doc.items():
            compressed_key = self._key_to_int.get(key, key)
            if isinstance(value, str) and value in self._val_to_int:
                compressed_value = self._val_to_int[value]
            else:
                compressed_value = value
            if compressed_key in result:
                raise ValueError("Duplicate map key after context compression")
            result[compressed_key] = compressed_value
        return result

    def decompress(self, doc: dict) -> dict:
        """Decompress integer keys and integer values back to strings."""
        result = {}
        for key, value in doc.items():
            if type(key) is int and key in self._int_to_key:
                decompressed_key = self._int_to_key[key]
            else:
                decompressed_key = key
            if type(value) is int and value in self._int_to_val:
                decompressed_value = self._int_to_val[value]
            else:
                decompressed_value = value
            if decompressed_key in result:
                raise ValueError("Duplicate map key after context expansion")
            result[decompressed_key] = decompressed_value
        return result


# =====================================================================
# Encode
# =====================================================================

def encode(
    doc: dict,
    annotation: Annotation,
    context_registry: Optional[ContextRegistry] = None,
) -> bytes:
    """Encode a JSON-LD document + annotation to CBOR-LD-ex bytes.

    Wire structure:
      CBOR map = {
        ...data fields (integer keys if registry provided)...,
        ANNOTATION_TERM_ID: Tag(60100, annotation_bytes)
      }

    The annotation key is ALWAYS the protocol-defined integer term ID
    (60100). The value must be a Tag(60100) wrapping a byte string.
    """
    return _encode(doc, annotation, context_registry, preferred=False)


def encode_preferred(
    doc: dict,
    annotation: Annotation,
    context_registry: Optional[ContextRegistry] = None,
) -> bytes:
    """Choose the shortest exact CBOR width for document floats only.

    Preserve signed zero, infinity, map order and opaque annotation bytes.
    NaN payloads are not portable. Use encode() for legacy NaN handling.
    This is not a deterministic map-ordering or signing profile.
    """
    return _encode(doc, annotation, context_registry, preferred=True)


def _write_float(encoder: cbor2.CBOREncoder, item: float) -> None:
    value = float.__float__(item)
    if math.isnan(value):
        raise ValueError("NaN is outside the preferred document float profile")
    # Canonicalize the scalar alone. Applying canonical=True to the document
    # would also reorder maps, unlike Rust's ciborium writer.
    encoder.write(cbor2.dumps(value, canonical=True))


def _document_float_types(doc: Mapping) -> set[type]:
    """Reject NaN keys and find exact float subclasses for cbor2 dispatch."""
    types = set()
    seen = set()

    def visit(value, in_key):
        if isinstance(value, float):
            # NaN is unequal to itself in Python. Even identical CBOR keys
            # can survive dict insertion, and cbor2 may discard payload bits.
            if in_key and math.isnan(value):
                raise ValueError("NaN is unsupported in map keys")
            types.add(type(value))
            return
        if isinstance(value, (str, bytes, bytearray, memoryview, int)) or value is None:
            return
        # A shared tuple may appear as a value first and then as a key.
        marker = (id(value), in_key)
        if marker in seen:
            return
        seen.add(marker)
        if isinstance(value, Mapping):
            for key, item in value.items():
                visit(key, True)
                visit(item, in_key)
        elif isinstance(value, (Sequence, set, frozenset)):
            for item in value:
                visit(item, in_key)
        elif isinstance(value, cbor2.CBORTag):
            visit(value.value, in_key)

    visit(doc, False)
    return types


def _encode(doc, annotation, context_registry, *, preferred):
    if context_registry is not None:
        data = context_registry.compress(doc)
    else:
        data = dict(doc)

    if ANNOTATION_TERM_ID in data:
        raise ValueError("Document uses the reserved annotation term ID")

    ann_bytes = encode_annotation(annotation)
    ann_tagged = cbor2.CBORTag(CBOR_TAG_CBORLD_EX, ann_bytes)
    data[ANNOTATION_TERM_ID] = ann_tagged

    # Raw CBORTag inputs can hide equivalent keys even in tuples or nested
    # maps. Ordinary Python ints already have value-based dict semantics.
    explicit_bignum = False

    def write_tag(encoder: cbor2.CBOREncoder, item: cbor2.CBORTag) -> None:
        nonlocal explicit_bignum
        if item.tag in (2, 3):
            if not isinstance(item.value, bytes):
                raise ValueError("Bignum must contain a byte string")
            explicit_bignum = True
            n = int.from_bytes(item.value, "big")
            encoder.encode_int(n if item.tag == 2 else -1 - n)
        else:
            encoder.encode_semantic(item.tag, item.value)

    encoders = {cbor2.CBORTag: write_tag}
    float_types = _document_float_types(data)
    if preferred:
        encoders[float] = _write_float
        encoders.update(dict.fromkeys(float_types, _write_float))
    wire = cbor2.dumps(data, encoders=encoders)
    if explicit_bignum:
        try:
            cbor2.loads(wire, allow_duplicate_keys=False)
        except cbor2.CBORDecodeError as exc:
            raise ValueError(str(exc)) from exc
    return wire


# =====================================================================
# Decode
# =====================================================================

def decode(
    data: bytes,
    context_registry: Optional[ContextRegistry] = None,
) -> tuple[dict, Annotation]:
    """Decode a message, rejecting duplicate keys at every map depth.

    cbor2 resolves tags 2/3 to Python integers before checking each key.
    The dictionary alone would have already lost earlier occurrences.
    """
    cbor_map = _load_one(data)

    if not isinstance(cbor_map, dict):
        raise ValueError(
            f"Expected CBOR map, got {type(cbor_map).__name__}"
        )

    _document_float_types(cbor_map)

    # Python dict lookup alone would also match 60100.0. Only an integer
    # (including a decoded bignum) can name the annotation.
    if not any(type(k) is int and k == ANNOTATION_TERM_ID for k in cbor_map):
        raise ValueError(
            f"No annotation found at term ID {ANNOTATION_TERM_ID} "
            f"in CBOR-LD-ex message"
        )

    annotation = decode_annotation(_annotation_bytes(cbor_map.pop(ANNOTATION_TERM_ID)))

    if context_registry is not None:
        doc = context_registry.decompress(cbor_map)
    else:
        doc = cbor_map

    return (doc, annotation)


# =====================================================================
# Bit-Level Information Analysis — §11 (Compression Analysis)
# =====================================================================

# State-space sizes for header fields.
# H(field) = log2(number_of_valid_states)  [Shannon 1948]
#
# Fields with power-of-2 state counts are perfectly packed;
# fields with non-power-of-2 counts have unavoidable waste bits.

_COMPLIANCE_STATUS_STATES = 3     # compliant, non_compliant, insufficient
_DELEGATION_FLAG_STATES = 2
_ORIGIN_TIER_STATES = 3           # 3 defined tiers (reserved excluded)
_HAS_OPINION_STATES = 2
_PRECISION_MODE_STATES = 4        # 4 defined modes: 8/16/32/delta (§4.3, v0.4.0+)
_OPERATOR_ID_STATES = 13          # 13 defined operators (Table 2)
_REASONING_CONTEXT_STATES = 16    # 4-bit field, full range usable
_CONTEXT_VERSION_STATES = 16
_HAS_MULTINOMIAL_STATES = 2
_SUB_TIER_DEPTH_T2_STATES = 8     # 3-bit field (Tier 2)
_SUB_TIER_DEPTH_T3_STATES = 16    # 4-bit field (Tier 3)
_SOURCE_COUNT_STATES = 256        # 8-bit field
_HAS_EXTENDED_CONTEXT_STATES = 2
_HAS_PROVENANCE_CHAIN_STATES = 2
_HAS_TRUST_INFO_STATES = 2


def _log2_safe(n: int) -> float:
    """Shannon information content: log2(n) for n >= 1."""
    if n < 1:
        return 0.0
    return math.log2(n)


def _opinion_information_bits(precision: int) -> float:
    """Compute the Shannon information content of an opinion tuple.

    For n-bit quantization, the opinion (b̂, d̂, û, â) has:
      - b̂ and d̂ are jointly constrained by b̂ + d̂ ≤ 2ⁿ−1.
        Valid pairs = ∑_{s=0}^{max_val} (s+1) = (max_val+1)(max_val+2)/2.
      - û is derived (0 additional bits).
      - â has 2ⁿ distinct values (independent).

    For 32-bit IEEE 754 mode: 24 effective mantissa bits × 3
    independent components (b, d, a; u derived from b+d+u=1).
    """
    if precision == 32:
        return 24.0 * 3

    max_val = (1 << precision) - 1
    valid_bd_pairs = (max_val + 1) * (max_val + 2) // 2
    bd_bits = _log2_safe(valid_bd_pairs)
    a_bits = _log2_safe(max_val + 1)

    return bd_bits + a_bits


def _opinion_wire_bits(precision: int) -> int:
    """Wire cost of an opinion tuple in bits.

    Only 3 values are transmitted (b̂, d̂, â). û is derived by decoder.
    """
    if precision == 32:
        return 3 * 32   # 3 × IEEE 754 float32
    return 3 * precision  # 3 × n-bit unsigned integers


def annotation_information_bits(annotation: Annotation) -> dict:
    """Compute the Shannon information content of a CBOR-LD-ex annotation.

    Returns a detailed breakdown: per-field information content (bits),
    wire cost (bits), and bit efficiency (information / wire cost).

    This is the core §11 metric. Efficiency of 100% means every wire
    bit carries one bit of information. Fixed-width field encodings
    waste bits when the state count is not a power of 2.

    References:
        Shannon, C.E. (1948). A Mathematical Theory of Communication.
        Jøsang, A. (2016). Subjective Logic. Springer.
        FORMAL_MODEL.md §4, §5.
    """
    header = annotation.header
    fields: dict[str, float] = {}

    # ── Shared header fields (byte 0, all tiers) ─────────────────
    fields["compliance_status"] = _log2_safe(_COMPLIANCE_STATUS_STATES)
    fields["delegation_flag"] = _log2_safe(_DELEGATION_FLAG_STATES)
    fields["origin_tier"] = _log2_safe(_ORIGIN_TIER_STATES)
    fields["has_opinion"] = _log2_safe(_HAS_OPINION_STATES)
    fields["precision_mode"] = _log2_safe(_PRECISION_MODE_STATES)

    header_wire_bits = 8  # 1 byte for Tier 1

    if isinstance(header, (Tier2Header, Tier3Header)):
        fields["operator_id"] = _log2_safe(_OPERATOR_ID_STATES)
        fields["reasoning_context"] = _log2_safe(_REASONING_CONTEXT_STATES)
        header_wire_bits = 32

    if isinstance(header, Tier2Header):
        fields["context_version"] = _log2_safe(_CONTEXT_VERSION_STATES)
        fields["has_multinomial"] = _log2_safe(_HAS_MULTINOMIAL_STATES)
        fields["sub_tier_depth"] = _log2_safe(_SUB_TIER_DEPTH_T2_STATES)
        fields["source_count"] = _log2_safe(_SOURCE_COUNT_STATES)

    if isinstance(header, Tier3Header):
        fields["has_extended_context"] = _log2_safe(_HAS_EXTENDED_CONTEXT_STATES)
        fields["has_provenance_chain"] = _log2_safe(_HAS_PROVENANCE_CHAIN_STATES)
        fields["has_multinomial"] = _log2_safe(_HAS_MULTINOMIAL_STATES)
        fields["has_trust_info"] = _log2_safe(_HAS_TRUST_INFO_STATES)
        fields["sub_tier_depth"] = _log2_safe(_SUB_TIER_DEPTH_T3_STATES)

    # ── Opinion payload ──────────────────────────────────────────
    opinion_info_bits = 0.0
    opinion_wire_bits = 0

    if header.has_opinion and annotation.opinion is not None:
        if header.precision_mode == PrecisionMode.DELTA_8:
            # Delta mode (§7.6): two signed int8 values, each with
            # 256 states. log₂(256) + log₂(256) = 16 bits exactly.
            # Wire cost: 2 bytes = 16 bits. 100% efficiency.
            opinion_info_bits = 16.0
            opinion_wire_bits = 16
        else:
            precision_map = {
                PrecisionMode.BITS_8: 8,
                PrecisionMode.BITS_16: 16,
                PrecisionMode.BITS_32: 32,
            }
            precision = precision_map[header.precision_mode]
            opinion_info_bits = _opinion_information_bits(precision)
            opinion_wire_bits = _opinion_wire_bits(precision)
        fields["opinion_tuple"] = opinion_info_bits

    # ── Totals ───────────────────────────────────────────────────
    header_info_bits = sum(
        v for k, v in fields.items() if k != "opinion_tuple"
    )
    total_info_bits = header_info_bits + opinion_info_bits
    total_wire_bits = header_wire_bits + opinion_wire_bits

    return {
        "fields": fields,
        "header_info_bits": header_info_bits,
        "header_wire_bits": header_wire_bits,
        "header_efficiency": (
            header_info_bits / header_wire_bits
            if header_wire_bits > 0 else 0.0
        ),
        "opinion_info_bits": opinion_info_bits,
        "opinion_wire_bits": opinion_wire_bits,
        "opinion_efficiency": (
            opinion_info_bits / opinion_wire_bits
            if opinion_wire_bits > 0 else 0.0
        ),
        "total_info_bits": total_info_bits,
        "total_wire_bits": total_wire_bits,
        "bit_efficiency": (
            total_info_bits / total_wire_bits
            if total_wire_bits > 0 else 0.0
        ),
    }


# =====================================================================
# Provenance Block Shannon Analysis — §4.7.5, §9.4, §11
# =====================================================================

# Provenance entry field state counts — every number must be justified.
# These reuse the annotation-level constants where fields overlap.
_PROV_PRECISION_BIT_HIGH_STATES = 1  # Always 0 for provenance (§9.4): DEAD BIT
_PROV_HAS_CORRECTION_STATES = 2     # §4.7.5: 0 or 1
_PROV_TIMESTAMP_BITS = 32            # uint32, full range
_PROV_DIGEST_BITS_STANDARD = 64      # 64-bit truncated SHA-256
_PROV_DIGEST_BITS_AUDIT = 128        # 128-bit audit-grade
_PROV_CORRECTION_BITS_PER_ENTRY = 3  # c_b, c_d, c_a
_PROV_CHAIN_LENGTH_STATES = 256      # uint8


def provenance_block_information_bits(
    entries: list[ProvenanceEntry],
    audit_grade: bool = False,
) -> dict:
    """Shannon information analysis of a provenance block (§4.7.5, §9.4).

    Computes per-entry and block-level information content, wire cost,
    and bit efficiency. Accounts for the correction block overhead
    including byte-boundary padding waste.

    Every field is accounted for. Every bit of waste is identified.

    Args:
        entries: List of ProvenanceEntry objects.
        audit_grade: If True, use 24-byte (192-bit) entry layout.

    Returns:
        Dict with per-field breakdown, per-entry totals, correction
        block accounting, and overall block efficiency.
    """
    entry_size = AUDIT_ENTRY_SIZE if audit_grade else PROVENANCE_ENTRY_SIZE
    entry_wire_bits = entry_size * 8
    digest_bits = _PROV_DIGEST_BITS_AUDIT if audit_grade else _PROV_DIGEST_BITS_STANDARD

    # ── Per-entry field breakdown ───────────────────────────────────
    fields = {}
    fields["origin_tier"] = _log2_safe(_ORIGIN_TIER_STATES)
    fields["operator_id"] = _log2_safe(_OPERATOR_ID_STATES)
    fields["precision_bit_high"] = 0.0  # Dead bit: 1 state → 0 info bits
    fields["has_correction"] = _log2_safe(_PROV_HAS_CORRECTION_STATES)

    # Opinion: provenance always 8-bit (§9.4). Same constraint as annotation.
    max_val_8 = 255
    valid_bd_pairs = (max_val_8 + 1) * (max_val_8 + 2) // 2  # 32896
    fields["opinion_bd"] = _log2_safe(valid_bd_pairs)
    fields["opinion_a"] = _log2_safe(max_val_8 + 1)  # 256 states

    fields["timestamp"] = float(_PROV_TIMESTAMP_BITS)
    fields["prev_digest"] = float(digest_bits)

    per_entry_info = sum(fields.values())

    # ── Chain length field ────────────────────────────────────────
    chain_length_info = _log2_safe(_PROV_CHAIN_LENGTH_STATES)  # 8.0
    chain_length_wire = 8  # 1 byte

    # ── Correction block ──────────────────────────────────────
    num_corrected = sum(1 for e in entries if e.has_correction)
    correction_info_bits = num_corrected * _PROV_CORRECTION_BITS_PER_ENTRY
    if correction_info_bits > 0:
        # Pad to byte boundary: ceil(info_bits / 8) * 8
        correction_wire_bits = ((correction_info_bits + 7) // 8) * 8
    else:
        correction_wire_bits = 0
    correction_pad_bits = correction_wire_bits - correction_info_bits

    # ── Totals ──────────────────────────────────────────────
    n = len(entries)
    total_info = chain_length_info + n * per_entry_info + correction_info_bits
    total_wire = chain_length_wire + n * entry_wire_bits + correction_wire_bits

    return {
        "fields": fields,
        "per_entry_info_bits": per_entry_info,
        "per_entry_wire_bits": entry_wire_bits,
        "per_entry_efficiency": (
            per_entry_info / entry_wire_bits if entry_wire_bits > 0 else 0.0
        ),
        "chain_length_info_bits": chain_length_info,
        "chain_length_wire_bits": chain_length_wire,
        "num_entries": n,
        "num_corrected": num_corrected,
        "correction_info_bits": correction_info_bits,
        "correction_wire_bits": correction_wire_bits,
        "correction_pad_bits": correction_pad_bits,
        "total_info_bits": total_info,
        "total_wire_bits": total_wire,
        "bit_efficiency": (
            total_info / total_wire if total_wire > 0 else 0.0
        ),
    }


# =====================================================================
# Payload Comparison — §11 / Appendix C
# =====================================================================

def _annotation_to_jsonld(annotation: Annotation) -> dict:
    """Convert annotation to its verbose JSON-LD text representation."""
    result: dict = {}

    status_names = {
        ComplianceStatus.COMPLIANT: "compliant",
        ComplianceStatus.NON_COMPLIANT: "non_compliant",
        ComplianceStatus.INSUFFICIENT: "insufficient",
    }
    result["complianceStatus"] = status_names.get(
        annotation.header.compliance_status, "unknown"
    )

    if annotation.header.has_opinion and annotation.opinion is not None:
        if annotation.header.precision_mode == PrecisionMode.DELTA_8:
            # Delta mode (§7.6): cannot dequantize without previous
            # state. Report the raw deltas honestly.
            delta_b, delta_d = annotation.opinion
            result["opinion"] = {
                "delta_belief": delta_b,
                "delta_disbelief": delta_d,
            }
        else:
            precision_map = {
                PrecisionMode.BITS_8: 8,
                PrecisionMode.BITS_16: 16,
                PrecisionMode.BITS_32: 32,
            }
            precision = precision_map[annotation.header.precision_mode]

            if precision == 32:
                b, d, u, a = annotation.opinion
            else:
                b, d, u, a = dequantize_binomial(
                    *annotation.opinion, precision=precision
                )

            result["opinion"] = {
                "belief": b, "disbelief": d,
                "uncertainty": u, "baseRate": a,
            }

    result["reasoningBackend"] = "subjective_logic"

    header = annotation.header
    if isinstance(header, (Tier2Header, Tier3Header)):
        result["operatorId"] = int(header.operator_id)
        result["reasoningContext"] = header.reasoning_context

    if isinstance(header, Tier2Header):
        result["sourceCount"] = header.source_count

    return result


def _annotation_to_cbor_ld_bytes(annotation: Annotation) -> bytes:
    """Encode annotation as standard CBOR-LD (integer keys, CBOR values).

    This is what CBOR-LD would look like if it tried to carry the same
    annotation information as standard CBOR key-value pairs — no bit
    packing, just the most compact standard CBOR representation possible
    with fully compressed integer keys.

    This is the fair comparison baseline: same information, CBOR-LD's
    best encoding vs CBOR-LD-ex's bit-packed encoding.
    """
    # Integer keys: most compact standard CBOR-LD can achieve
    # 0=complianceStatus, 1=opinion(map), 2=reasoningBackend
    cbor_ann: dict = {
        0: int(annotation.header.compliance_status),
    }

    if annotation.header.has_opinion and annotation.opinion is not None:
        if annotation.header.precision_mode == PrecisionMode.DELTA_8:
            # Delta mode: CBOR-LD baseline encodes the raw deltas
            delta_b, delta_d = annotation.opinion
            cbor_ann[1] = {0: delta_b, 1: delta_d}
        else:
            precision_map = {
                PrecisionMode.BITS_8: 8,
                PrecisionMode.BITS_16: 16,
                PrecisionMode.BITS_32: 32,
            }
            precision = precision_map[annotation.header.precision_mode]

            if precision == 32:
                b, d, u, a = annotation.opinion
            else:
                b, d, u, a = dequantize_binomial(
                    *annotation.opinion, precision=precision
                )

            # CBOR encodes floats natively — still 4+ bytes each
            cbor_ann[1] = {0: b, 1: d, 2: u, 3: a}

    # Tier 2/3 fields
    header = annotation.header
    if isinstance(header, (Tier2Header, Tier3Header)):
        cbor_ann[2] = int(header.operator_id)
        cbor_ann[3] = header.reasoning_context

    if isinstance(header, Tier2Header):
        cbor_ann[4] = header.source_count

    return cbor2.dumps(cbor_ann)


def payload_comparison(
    doc: dict,
    annotation: Annotation,
    context_registry: Optional[ContextRegistry] = None,
) -> dict:
    """Compare payload sizes across JSON-LD, CBOR-LD, and CBOR-LD-ex.

    Produces both byte-level and BIT-LEVEL analysis:

    Byte-level (4-way comparison):
      - JSON-LD: document + annotation as verbose JSON text.
      - CBOR-LD (data only): data without annotation (semantic loss).
      - CBOR-LD (with annotation): data + annotation as standard CBOR
        key-value pairs. THE FAIR COMPARISON — same information as
        CBOR-LD-ex but without bit-packing.
      - CBOR-LD-ex: data + bit-packed annotation with Tag(60100).

    Bit-level (annotation-only analysis):
      - Shannon information content (theoretical minimum).
      - CBOR-LD-ex wire cost (bit-packed encoding).
      - CBOR-LD wire cost (standard CBOR encoding of same info).
      - JSON-LD wire cost (verbose text).
      - Bit efficiency for each encoding.

    The key finding: CBOR-LD-ex is SMALLER than CBOR-LD for the same
    semantic content. Bit-packing the annotation beats standard CBOR
    encoding by ~10× even with fully compressed integer keys.
    """
    # ── JSON-LD: verbose text ────────────────────────────────────
    jsonld_full = dict(doc)
    jsonld_full[_ANNOTATION_JSONLD_KEY] = _annotation_to_jsonld(annotation)
    json_ld_bytes = json.dumps(
        jsonld_full, separators=(",", ":"), sort_keys=False
    ).encode("utf-8")

    # ── CBOR-LD (data only): no annotation semantics ─────────────
    if context_registry is not None:
        cbor_data = context_registry.compress(doc)
    else:
        cbor_data = dict(doc)
    cbor_ld_data_only_bytes = cbor2.dumps(cbor_data)

    # ── CBOR-LD (with annotation): fair comparison ───────────────
    # Same information as CBOR-LD-ex, encoded as standard CBOR
    # key-value pairs. No bit-packing — just the best CBOR-LD can do.
    cbor_ld_with_ann_data = dict(cbor_data)
    cbor_ld_with_ann_data[ANNOTATION_TERM_ID] = cbor2.loads(
        _annotation_to_cbor_ld_bytes(annotation)
    )
    cbor_ld_with_ann_bytes = cbor2.dumps(cbor_ld_with_ann_data)

    # ── CBOR-LD-ex: bit-packed annotation ────────────────────────
    cbor_ld_ex_bytes = encode(
        doc, annotation, context_registry=context_registry,
    )

    # ── Byte-level sizes ─────────────────────────────────────────
    json_ld_size = len(json_ld_bytes)
    cbor_ld_data_only_size = len(cbor_ld_data_only_bytes)
    cbor_ld_with_ann_size = len(cbor_ld_with_ann_bytes)
    cbor_ld_ex_size = len(cbor_ld_ex_bytes)

    # ── Bit-level annotation-only analysis ───────────────────────
    ann_analysis = annotation_information_bits(annotation)

    # JSON-LD annotation text
    jsonld_ann_text = json.dumps(
        _annotation_to_jsonld(annotation), separators=(",", ":"),
    ).encode("utf-8")
    jsonld_ann_bits = len(jsonld_ann_text) * 8

    # CBOR-LD annotation (standard CBOR, integer keys — best it can do)
    cbor_ld_ann_bytes_raw = _annotation_to_cbor_ld_bytes(annotation)
    cbor_ld_ann_bits = len(cbor_ld_ann_bytes_raw) * 8

    # CBOR-LD-ex annotation (bit-packed payload only)
    cbor_ld_ex_ann_payload = encode_annotation(annotation)
    cbor_ld_ex_ann_bits = len(cbor_ld_ex_ann_payload) * 8

    info_bits = ann_analysis["total_info_bits"]

    # ── Semantic completeness ────────────────────────────────────
    cbor_ld_ex_fields = ["data", "compliance_status"]
    if annotation.header.has_opinion and annotation.opinion is not None:
        cbor_ld_ex_fields.append("opinion")
    if isinstance(annotation.header, (Tier2Header, Tier3Header)):
        cbor_ld_ex_fields.append("operator_provenance")
    if isinstance(annotation.header, Tier2Header):
        cbor_ld_ex_fields.append("source_count")

    return {
        # ── Byte-level sizes (full message) ──────────────────────
        "json_ld_bytes": json_ld_bytes,
        "cbor_ld_bytes": cbor_ld_data_only_bytes,
        "cbor_ld_with_ann_bytes": cbor_ld_with_ann_bytes,
        "cbor_ld_ex_bytes": cbor_ld_ex_bytes,
        "json_ld_size": json_ld_size,
        "cbor_ld_size": cbor_ld_data_only_size,
        "cbor_ld_with_ann_size": cbor_ld_with_ann_size,
        "cbor_ld_ex_size": cbor_ld_ex_size,
        "cbor_ld_reduction": 1.0 - (cbor_ld_data_only_size / json_ld_size),
        "cbor_ld_ex_reduction": 1.0 - (cbor_ld_ex_size / json_ld_size),

        # ── The critical comparison: CBOR-LD-ex vs CBOR-LD ──────
        # Same information. Bit-packing wins.
        "cbor_ld_ex_vs_cbor_ld_ann_ratio": (
            cbor_ld_with_ann_size / cbor_ld_ex_size
            if cbor_ld_ex_size > 0 else 0.0
        ),
        "cbor_ld_ex_smaller_than_cbor_ld": (
            cbor_ld_ex_size < cbor_ld_with_ann_size
        ),

        # ── Bit-level annotation analysis (§11) ─────────────────
        "annotation_analysis": ann_analysis,
        "annotation_info_bits": info_bits,

        # Per-encoding annotation wire cost and efficiency
        "jsonld_annotation_bits": jsonld_ann_bits,
        "jsonld_annotation_bit_efficiency": (
            info_bits / jsonld_ann_bits if jsonld_ann_bits > 0 else 0.0
        ),
        "cbor_ld_annotation_bits": cbor_ld_ann_bits,
        "cbor_ld_annotation_bit_efficiency": (
            info_bits / cbor_ld_ann_bits if cbor_ld_ann_bits > 0 else 0.0
        ),
        "cbor_ld_ex_annotation_bits": cbor_ld_ex_ann_bits,
        "cbor_ld_ex_annotation_bit_efficiency": (
            ann_analysis["bit_efficiency"]
        ),

        # Compression ratios (annotation only)
        "annotation_ratio_jsonld_vs_ex": (
            jsonld_ann_bits / cbor_ld_ex_ann_bits
            if cbor_ld_ex_ann_bits > 0 else 0.0
        ),
        "annotation_ratio_cbor_ld_vs_ex": (
            cbor_ld_ann_bits / cbor_ld_ex_ann_bits
            if cbor_ld_ex_ann_bits > 0 else 0.0
        ),

        # ── Semantic completeness ────────────────────────────────
        "semantic_fields": {
            "json_ld": ["data"],
            "cbor_ld": ["data"],
            "cbor_ld_ex": cbor_ld_ex_fields,
        },
    }
