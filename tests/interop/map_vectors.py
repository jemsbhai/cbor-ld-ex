"""Generate 780 additional wire-level cases for the 97 fixed map fixtures."""
KEY, TAG = "19eac4", "d9eac44100"
ANN = KEY + TAG


def head(major, n):
    first = major << 5
    if n < 24:
        return f"{first+n:02x}"
    for offset, size in enumerate((1, 2, 4, 8)):
        if n < 1 << (size * 8):
            return f"{first+24+offset:02x}" + n.to_bytes(size, "big").hex()
    raise ValueError(n)


def string(data):
    return head(2, len(data)) + data.hex()


def sweep():
    # Wire bytes constructed directly. Building a dict loses duplicate pairs.
    starts = (0, 1, 5, 23, 24, 255, 256, 60100, 65535, 65536, 2**32 - 1,
              2**32, 2**53 + 1, 2**63 - 1, 2**63, 2**64 - 1)
    for sign in (0, 1):
        for n in starts:
            plain = head(sign, n)
            tag = head(6, 2 + sign)
            mag = n.to_bytes((n.bit_length() + 7) // 8, "big")
            for pad in (0, 1, 17, 64):
                prefix = bytes(pad)
                for chunked in (False, True):
                    bstr = ("5f" + string(prefix) + string(mag) + "ff"
                            if chunked else string(prefix + mag))
                    key = tag + bstr
                    base = f"s{sign}-n{n}-p{pad}-c{int(chunked)}"
                    if plain == KEY:
                        one, norm = "a1" + key + TAG, "a1" + ANN
                        dup = "a2" + ANN + key + "d9eac44140"
                    else:
                        one = "a2" + key + "01" + ANN
                        norm = "a2" + plain + "01" + ANN
                        dup = "a3" + plain + "01" + key + "02" + ANN
                    yield (base, "-", one, "ok", norm)
                    yield (base + "-dup", "-", dup, "duplicate", "-")
                    nested = "bf617881bf" + key + "01" + plain + "02ff" + ANN + "ff"
                    yield (base + "-nested", "-", nested, "duplicate", "-")
    # Exercise the existing opinion encodings behind the same map checks.
    for tier, rest in enumerate(("", "111002", "110000")):
        for mode, opinion in enumerate(("d90d80", "800010008000",
                                        "3f0000003e8000003f000000", "01ff")):
            payload = bytes.fromhex(f"{8*tier+4+mode:02x}" + rest + opinion)
            val = "d9eac4" + string(payload)
            wire = "a2c2420005c340c24300eac4" + val
            norm = "a20520" + KEY + val
            yield (f"tier{tier+1}-mode{mode}", "-", wire, "ok", norm)
