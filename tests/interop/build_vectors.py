"""Independent reference. Pass --check to verify the TSV or print it to stdout."""
import argparse
from itertools import product
from pathlib import Path
import struct


def csv(values):
    return ",".join(map(str, values))


def packed(pairs):
    bits = "".join(f"{value:0{width}b}" for value, width in pairs)
    bits += "0" * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, "big")


def extension(time, triggers):
    if not time and not triggers:
        return b""
    pairs = [(int(bool(time)), 1), (int(bool(triggers)), 1)]
    if time:
        pairs.extend([(time[0], 2), (time[1], 8)])
    if triggers:
        pairs.append((len(triggers), 3))
        for kind, param in triggers:
            pairs.append((kind, 2))
            if kind < 2:
                pairs.append((param, 8))
    return packed(pairs)


def opinion(mode, values):
    if mode == "-":
        return b""
    if mode == "d":
        return struct.pack(">bb", *values)
    b, d, _, a = values
    if mode == 32:
        return struct.pack(">fff", b, d, a)
    scale = (1 << mode) - 1
    qb, qd, qa = [round(x * scale) for x in (b, d, a)]
    if qb + qd > scale:
        fb, fd = b * scale % 1, d * scale % 1
        if fb > fd or (fb == fd and qa % 2):
            qb -= 1
        else:
            qd -= 1
    return struct.pack({8: ">BBB", 16: ">HHH"}[mode], qb, qd, qa)


def annotation(name, tier, mode, values, status=0, flag=0, meta=(), time=(),
               triggers=(), origin="reconstructed", expected=None):
    selector = {"-": 0, 8: 4, 16: 5, 32: 6, "d": 7}[mode]
    header = bytes([status * 64 + flag * 32 + (tier - 1) * 8 + selector])
    if tier == 2:
        op, ctx, version, depth, sources = meta
        header += bytes([op * 16 + ctx, version * 16 + depth, sources])
    elif tier == 3:
        op, ctx, depth = meta
        header += bytes([op * 16 + ctx, depth, 0])
    wire = header + opinion(mode, values) + extension(time, triggers)
    if expected is not None and expected != wire.hex():
        raise ValueError(f"{name}: {expected} differs from {wire.hex()}")
    return (name, origin, tier, status, flag, mode, csv(meta) or "-", csv(values) or "-",
            csv(time) or "-", "|".join(map(csv, triggers)) or "-", wire.hex())


def project(values, width):
    if width == 32:
        return [int.from_bytes(struct.pack(">f", x), "big") for x in values]
    limit = (1 << width) - 1
    scaled = [x * limit for x in values]
    integers = list(map(round, scaled))
    delta = limit - sum(integers)
    # Definition 11 ranks by fractional part, retaining index order on ties.
    order = sorted(range(len(values)), key=lambda i: scaled[i] % 1, reverse=delta < 0)
    for i in order[:abs(delta)]:
        integers[i] += 1 if delta > 0 else -1
    return integers


def multi(name, width, beliefs, u, rates, expected=None):
    b = project([*beliefs, u], width)
    a = project(rates, width)
    sent = b[:-2] + b[-1:] + a[:-1]
    wire = packed([(len(rates), 4)] + [(n, width) for n in sent])
    if expected is not None and wire.hex() != expected:
        raise ValueError(f"{name}: multinomial disagrees with November fixture")
    data = f"{csv(beliefs)}|{u}|{csv(rates)}"
    return (name, "vectors" if expected else "reconstructed", "M", "-", "-",
            width, "-", data, "-", "-", wire.hex())


CANON = (0.85, 0.05, 0.10, 0.50)


def recovered():
    # These eight quantizer inputs and tuples survive. The compliant,
    # undelegated Tier 1 header is a reconstruction choice.
    for name, width, values, expected in [
        ("t1-clamp-tie-odd", 8, (.5, .5, 0, .75), "047f80bf"),
        ("t1-clamp-tie-odd-16", 16, (.5, .5, 0, .75), "057fff8000bfff"),
        ("t1-decimal-8", 8, (.1, .2, .7, .3), "041a334c"),
        ("t1-decimal-16", 16, (.1, .2, .7, .3), "05199a33334ccc"),
        ("t1-halfgrid-1", 8, (.2529411764705882, .2529411764705882,
                              .49411764705882355, .5), "04404080"),
        ("t1-halfgrid-2", 8, (.12745098039215685, .37450980392156863,
                              .4980392156862745, .2529411764705882), "04206040"),
        ("t1-halfgrid-3", 8, (.503921568627451, .12352941176470589,
                              .37254901960784315, .7509803921568627), "048020c0"),
        ("t1-halfgrid-4", 8, (.7509803921568627, .12745098039215685,
                              .12156862745098039, .12745098039215685), "04c02020"),
    ]:
        yield annotation(name, 1, width, values, origin="quantizer", expected=expected)
    yield annotation("t1-canon-32", 1, 32, CANON, origin="named",
                     expected="063f59999a3d4ccccd3f000000")
    for name, pair, expected in [
        ("basic", (10, -5), "070afb"), ("extremes", (-128, 127), "07807f"),
        ("zero", (0, 0), "070000"), ("max", (127, -128), "077f80"),
    ]:
        yield annotation(f"delta-{name}", 1, "d", pair, origin="named", expected=expected)
    for bits, expected in [(8, "37f4c1a55550"), (16, "37fff4ccc199a555555550")]:
        yield multi(f"multi_k3_{bits}", bits, [.5, .3, .1], .1, [1/3]*3, expected)
    yield multi("multi_k4_8", 8, [.4, .3, .2, .05], .05, [.25]*4, "4664c330d3f40400")
    yield multi("multi_k4_16", 16, [.7, .1, .1, .05], .05, [.4, .3, .2, .1],
                "4b332199a199a0ccd66664ccc33330")
    yield multi("multi_k5_8", 8, [.2]*5, 0, [.2]*5, "53333333300333333330")


def metadata(tier, i):
    if tier == 1:
        return ()
    if tier == 2:
        return (i % 13, i % 16, 15 - i % 16, i % 8, (1, 2, 255)[i % 3])
    return (i % 13, 15 - i % 16, i % 16)


def additions():
    # Two older cross-language examples. November membership is unknown.
    yield annotation("prior-tier1", 1, 8, CANON, origin="prior", expected="04d90d80")
    yield annotation("prior-tier2", 2, 8, CANON, meta=(1, 3, 1, 0, 5),
                     origin="prior", expected="0c131005d90d80")
    samples = [(1, 0, 0, 1), (0, 1, 0, 0), (0, 0, 1, .5),
               (.5, .5, 0, .5), (.01, .98, .01, .7), (.333, .333, .334, .125)]
    for tier in (1, 2, 3):
        for i, (mode, status, flag) in enumerate(product((8, 16, 32), range(3), range(2))):
            name = f"tier{tier}-p{mode}-s{status}-d{flag}"
            yield annotation(name, tier, mode, samples[i % 6], status, flag, metadata(tier, i))
        for i, pair in enumerate([(-1, 1), (127, 0), (0, -128), (-64, 63)]):
            yield annotation(f"tier{tier}-delta-{i}", tier, "d", pair, i % 3, i % 2,
                             metadata(tier, 18 + i))
        for s in range(3):
            yield annotation(f"tier{tier}-empty-s{s}", tier, "-", (), s, s % 2,
                             metadata(tier, 22 + s))
    # Payload-free triggers, maximum trigger count and all three decay codes.
    for tier, (mode, time, triggers) in product(range(1, 4), [
        (8, (0, 0), ()), (16, (1, 255), [(0, 0)]),
        (32, (2, 120), [(1, 255), (2, 0), (3, 0)]),
        ("d", (), [(0, 128), (1, 1)]),
    ]):
        yield annotation(f"tier{tier}-extension-{mode}", tier, mode,
                         (2, -3) if mode == "d" else CANON, 1, 1,
                         metadata(tier, 7), time, triggers)
    yield annotation("time-only", 1, "-", (), time=(0, 120), expected="008780")
    yield annotation("max-triggers", 3, 32, CANON, meta=(12, 15, 15), time=(1, 128),
                     triggers=[(0, 0), (0, 255), (1, 10), (1, 255), (2, 0), (3, 0), (0, 127)])
    for width in (8, 16, 32):
        for k, beliefs, u, rates in [
            (1, [.75], .25, [1]), (2, [.5, .25], .25, [.25, .75]),
            (7, [.125]*7, .125, [1/7]*7), (15, [.0625]*15, .0625, [1/15]*15),
        ]:
            yield multi(f"domain-{k}-p{width}", width, beliefs, u, rates)


def render():
    rows = [*recovered(), *additions()]
    if len(rows) != 121 or len({r[0] for r in rows}) != 121:
        raise ValueError("Expected 121 different case IDs")
    if len({r[2:10] for r in rows}) != 121:
        raise ValueError("Repeated logical input")
    header = "#id origin tier status delegated mode metadata opinion temporal triggers payload_hex"
    return header.replace(" ", "\t") + "\n" + "".join(
        "\t".join(map(str, r)) + "\n" for r in rows
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    if parser.parse_args().check:
        if Path(__file__).with_name("interop-121.tsv").read_text(encoding="utf8") != render():
            raise SystemExit("interop-121.tsv differs from independent reference")
        print("PASS 121 independently calculated payloads")
    else:
        print(render(), end="")
