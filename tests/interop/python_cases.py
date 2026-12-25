"""Python adapter shared by pytest and the two-checkout wire comparison."""
from dataclasses import replace
from pathlib import Path
from struct import pack, unpack

from cbor_ld_ex import annotations, codec, headers, opinions, temporal


def rows():
    path = Path(__file__).with_name("interop-121.tsv")
    cases = [line.split("\t") for line in path.read_text(encoding="utf8").splitlines()
             if line and not line.startswith("#")]
    ids = {c[0] for c in cases}
    if len(cases) != 121 or len(ids) != 121 or "" in ids:
        raise ValueError("Expected exactly 121 distinct nonempty case IDs")
    return cases


def floats(s):
    return list(map(float, s.split(",")))


def integers(s):
    return tuple(map(int, s.split(",")))


def f32(value):
    return unpack(">f", pack(">f", value))[0]


def check_multi(name, mode, data, golden, peer):
    bits = int(mode)
    b, u, a = data.split("|")
    q = opinions.quantize_multinomial(floats(b), float(u), floats(a), bits)
    wire = opinions.encode_multinomial_bytes(*q, precision=bits)
    assert wire == golden, f"{name}: multinomial payload"
    incoming = golden if peer is None else peer
    decoded = opinions.decode_multinomial_bytes(incoming, bits)
    if bits == 32:
        beliefs, uncertainty, rates = q
        sent_b = list(map(f32, beliefs[:-1]))
        sent_a = list(map(f32, rates[:-1]))
        sent_u = f32(uncertainty)
        q = (sent_b + [1 - sum(sent_b) - sent_u], sent_u, sent_a + [1 - sum(sent_a)])
    assert decoded == q, f"{name}: multinomial fields"
    assert opinions.encode_multinomial_bytes(*decoded, precision=bits) == incoming == wire, name
    return wire


def make_header(tier, status, flag, mode, metadata):
    precision = {"-": 0, "8": 0, "16": 1, "32": 2, "d": 3}[mode]
    args = (headers.ComplianceStatus(int(status)), {"1": True, "0": False}[flag],
            mode != "-", headers.PrecisionMode(precision))
    if tier == "1":
        assert metadata == "-"
        return headers.Tier1Header(*args)
    if tier == "2":
        op, ctx, version, depth, count = integers(metadata)
        return headers.Tier2Header(*args, headers.OperatorId(op), ctx, version, False, depth, count)
    if tier == "3":
        op, ctx, depth = integers(metadata)
        return headers.Tier3Header(*args, headers.OperatorId(op), ctx, False, False,
                                   False, False, depth)
    raise ValueError(f"Unknown tier {tier}")


def verify(row, peer=None):
    """Emit locally encoded bytes and verify inbound fields and exact re-encoding."""
    name, source, tier, status, flag, mode, meta, data, time, events, expected = row
    golden = bytes.fromhex(expected)
    assert source and golden, name
    if tier == "M":
        assert [status, flag, meta, time, events] == ["-"] * 5, name
        return check_multi(name, mode, data, golden, peer)

    header = make_header(tier, status, flag, mode, meta)
    if mode == "-":
        assert data == "-", name
        opinion = None
    elif mode == "d":
        opinion = integers(data)
    else:
        opinion = opinions.quantize_binomial(*floats(data), precision=int(mode))
    block = None if time == "-" else temporal.TemporalBlock(*integers(time))
    triggers = None if events == "-" else [
        temporal.Trigger(*integers(pair)) for pair in events.split("|")
    ]
    ext = temporal.ExtensionBlock(block, triggers) if block or triggers else None
    ann = annotations.Annotation(header, opinion, ext)
    assert annotations.encode_annotation(ann) == golden, f"{name}: annotation payload"
    wire = codec.encode({"v": 1}, ann)
    n = len(golden)
    length = bytes([0x40 + n]) if n < 24 else bytes([0x58, n])
    framed = bytes.fromhex("a261760119eac4d9eac4") + length + golden
    assert wire == framed, f"{name}: document framing"

    if mode == "32":
        b, d, _, a = map(f32, opinion)
        ann = replace(ann, opinion=(b, d, 1.0 - b - d, a))
    assert annotations.decode_annotation(golden) == ann, f"{name}: annotation fields"
    incoming = framed if peer is None else peer
    doc, decoded = codec.decode(incoming)
    assert doc == {"v": 1} and type(doc["v"]) is int, f"{name}: document data"
    assert decoded == ann, f"{name}: document annotation"
    assert codec.encode(doc, decoded) == incoming == wire, f"{name}: round trip"
    return wire
