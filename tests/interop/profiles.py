"""Profile cases used in pytest and by the paired byte-exchange runner."""
from math import isnan
from struct import pack, unpack

from cbor_ld_ex import annotations, codec, compact, linked, security


def check_float(row, peer):
    name, bits, python, rust, preferred = row
    number, = unpack(">d", bytes.fromhex(bits))
    ann = annotations.decode_annotation(b"\0")
    fields = {"v": number}
    assert codec.encode(fields, ann).hex() == python, name
    for raw in (python, rust):
        doc, recovered = codec.decode(bytes.fromhex(raw))
        assert recovered == ann and list(doc) == ["v"] and type(doc["v"]) is float, name
        if isnan(number):
            assert isnan(doc["v"]), name
        else:
            assert pack(">d", doc["v"]).hex() == bits, name
            assert codec.encode_preferred(doc, recovered).hex() == preferred, name
    if preferred == "-":
        assert isnan(number) and peer is None
        try:
            codec.encode_preferred(fields, ann)
        except ValueError as exc:
            assert "NaN" in str(exc), name
            return None
        raise AssertionError(name)
    wire = codec.encode_preferred(fields, ann)
    assert wire.hex() == preferred, name
    incoming = wire if peer is None else peer
    decoded, ann2 = codec.decode(incoming)
    assert pack(">d", decoded["v"]).hex() == bits, name
    assert codec.encode_preferred(decoded, ann2) == incoming == wire, name
    return wire


def check_chain(row, peer):
    name, profile, t, base, entries, expected = row
    rows = [] if entries == "-" else [s.split(",") for s in entries.split("|")]
    incoming = bytes.fromhex(expected) if peer is None else peer
    if profile in ("standard", "audit"):
        audit = profile == "audit"
        assert t == base == "-"
        source = []
        for *fields, flag in rows:
            bits = (0, 0, 0) if flag == "-" else tuple(map(int, flag))
            assert len(bits) == 3
            source.append(security.ProvenanceEntry(*map(int, fields), b"", flag != "-", *bits))
        created = linked.link_entries(source, audit_grade=audit)
        wire = linked.encode_block(created, audit_grade=audit)
        decoded = linked.decode_block(incoming, audit_grade=audit)
        linked.verify_chain(decoded, audit_grade=audit)
        assert decoded == created and linked.encode_block(decoded, audit_grade=audit) == wire, name
        assert security.encode_provenance_block(decoded, audit_grade=audit) == wire, name
    else:
        assert profile in ("compact", "hardened")
        hardened = profile == "hardened"
        assert all(fields[-1] == "-" for fields in rows)
        values = tuple(compact.CompactEntry(*map(int, r[:-1])) for r in rows)
        wire = compact.encode_compact_chain(int(base), values, int(t), hardened=hardened)
        chain = compact.decode_compact_chain(incoming, int(t), hardened=hardened)
        assert chain.entries == values and chain.base_timestamp == int(base), name
        assert compact.encode_compact_chain(chain.base_timestamp, chain.entries, int(t),
                                            hardened=hardened) == wire, name
    assert wire == incoming and wire.hex() == expected, name
    return wire


def check_invalid(row, peer):
    name, profile, t, reason, raw = row
    assert peer is None and profile in ("standard", "audit", "compact", "hardened")
    messages = {"length": "length", "padding": "padding", "link-0": "entry 0",
                "link-1": "entry 1", "precision": "precision_mode",
                "syndrome": "syndrome", "digest": "digest"}
    data = bytes.fromhex(raw)
    try:
        if profile in ("standard", "audit"):
            audit = profile == "audit"
            decoded = linked.decode_block(data, audit_grade=audit)
            linked.verify_chain(decoded, audit_grade=audit)
        else:
            compact.decode_compact_chain(data, int(t), hardened=profile == "hardened")
    except ValueError as exc:
        assert messages[reason] in str(exc) or (reason == "length" and "Truncated" in str(exc)), name
        return None
    raise AssertionError(name)


CHECKS = {"float": check_float, "chain": check_chain, "reject": check_invalid}
