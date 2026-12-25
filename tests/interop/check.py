"""Verify either checkout or exchange actual bytes between two checkouts.

python tests/interop/check.py --python ../cbor-ld-ex --rust ../cborld-ex
Both paths are local. The Rust probe compiles in a disposable copy.
"""
import argparse
from collections import Counter
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import build_vectors
from map_vectors import sweep


def lines(text):
    return [line.split("\t") for line in text.splitlines() if line and not line.startswith("#")]


def load(py, rs):
    def shared(path):
        copies = [(root / "tests" / path).read_text(encoding="utf-8")
                  for root in (py, rs) if root is not None]
        if copies[0] != copies[-1]:
            raise ValueError(f"Partner checkouts differ in {path}")
        return copies[0]

    corpus = shared("interop/interop-121.tsv")
    if corpus != build_vectors.render():
        raise ValueError("121-case reference disagrees with checked-in fixture")
    history = lines(corpus)
    fixed = lines(shared("rfc8949-map-keys.tsv"))
    generated = list(sweep())
    if (len(history), len(fixed), len(generated)) != (121, 97, 780):
        raise ValueError("Wrong corpus size")
    if Counter(row[3] for row in fixed) != {"ok": 35, "duplicate": 49, "invalid": 13}:
        raise ValueError("Unexpected fixed map outcomes")
    if Counter(row[3] for row in generated) != {"ok": 268, "duplicate": 512}:
        raise ValueError("Unexpected generated map outcomes")
    cases = [("interop", row) for row in history]
    cases += [("map", row) for row in fixed + generated]
    for kind, path, count in (("float", "float-width", 28), ("chain", "provenance", 24),
                              ("reject", "provenance-invalid", 12)):
        rows = lines(shared(f"interop/{path}.tsv"))
        if len(rows) != count:
            raise ValueError(f"Wrong {kind} corpus size")
        cases.extend((kind, row) for row in rows)
    if len({r[0] for _, r in cases}) != len(cases):
        raise ValueError("Repeated case ID")
    return cases


def python_outputs(root, cases, peer=None):
    sys.path[:0] = [str(root / "src"), str(root / "tests/interop")]
    import cbor2
    import python_cases
    import profiles
    from cbor_ld_ex import codec

    if not Path(codec.__file__).resolve().is_relative_to(root / "src"):
        raise RuntimeError("Wrong Python codec imported")
    registry = codec.ContextRegistry({"x": 5, "neg": -1, "yes": 1}, {"code": 0, "v": -2})
    result = {}
    for kind, row in cases:
        name = row[0]
        incoming = None if peer is None or peer[name] == "-" else bytes.fromhex(peer[name])
        if kind == "interop":
            result[name] = python_cases.verify(row, incoming).hex()
            continue
        if kind in profiles.CHECKS:
            output = profiles.CHECKS[kind](row, incoming)
            result[name] = "-" if output is None else output.hex()
            continue
        _, mode, hex_data, expect, target = row
        wire = bytes.fromhex(hex_data)
        try:
            fields, ann = codec.decode(wire, {"-": None, "r": registry}[mode])
        except (ValueError, cbor2.CBORDecodeError) as exc:
            if expect == "ok" or (expect == "duplicate" and "duplicate" not in str(exc).lower()):
                raise AssertionError(f"{name}: expected {expect}, got {exc}") from exc
            result[name] = "-"
        else:
            output = codec.encode(fields, ann).hex()
            if expect != "ok" or output != target:
                raise AssertionError(f"{name}: expected {expect} {target}, got {output}")
            if incoming is not None:
                assert codec.encode(*codec.decode(incoming)) == incoming == bytes.fromhex(target), name
            result[name] = output
    return result


def rust_outputs(root, cases, peer=None):
    requests = []
    for kind, row in cases:
        incoming = "-" if peer is None else peer[row[0]]
        requests.append("\t".join((kind, incoming, *row)))
    with TemporaryDirectory() as directory:
        tmp = Path(directory)
        for filename in ("Cargo.toml", "Cargo.lock", "README.md"):
            shutil.copy2(root / filename, tmp / filename)
        shutil.copytree(root / "src", tmp / "src")
        example = tmp / "examples/interop"
        example.mkdir(parents=True)
        for source, target in (("probe.rs", "main.rs"), ("support.rs", "support.rs"),
                               ("profiles.rs", "profiles.rs")):
            shutil.copy2(root / "tests/interop" / source, example / target)
        response = subprocess.run(
            # A shared target cache can reuse an older same-version local copy.
            ["cargo", "run", "--locked", "--quiet", "--target-dir", str(tmp / "target"),
             "--example", "interop"],
            cwd=tmp, input="\n".join(requests) + "\n", text=True, check=True,
            stdout=subprocess.PIPE,
        )
    rows = lines(response.stdout)
    if [r[0] for r in rows] != [r[0] for _, r in cases]:
        raise ValueError("Rust probe returned missing, reordered or unexpected results")
    return dict(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--python", type=Path)
    ap.add_argument("--rust", type=Path)
    ap.add_argument("--results", type=Path, help="Optional per-case output TSV")
    args = ap.parse_args()
    if not __debug__:
        ap.error("Run without -O so field checks are enabled")
    if not args.python and not args.rust:
        ap.error("Choose --python, --rust or both")
    py = args.python and args.python.resolve()
    rs = args.rust and args.rust.resolve()
    cases = load(py, rs)
    python = python_outputs(py, cases) if py else None
    rust = rust_outputs(rs, cases, python) if rs else None
    if py and rs:
        if python != rust:
            raise AssertionError([name for name in python if python[name] != rust[name]])
        if python_outputs(py, cases, rust) != python:
            raise AssertionError("Python result changed on return trip")
        print("PASS both directions: 121 reconstructed + 303 map + 25 float + 24 chain exchanges each")
    result = python or rust
    if sum(x != "-" for x in result.values()) != 473:
        raise AssertionError("Unexpected success count")
    if args.results:
        with args.results.open("w", encoding="utf-8", newline="") as f:
            print("id", "group", "expect", "python_hex", "rust_hex", sep="\t", file=f)
            for kind, row in cases:
                name = row[0]
                outcome = row[3] if kind in ("map", "reject") else "ok"
                if kind == "float" and row[-1] == "-":
                    outcome = "nan"
                if (result[name] != "-") != (outcome == "ok"):
                    raise AssertionError(f"{name}: unexpected result")
                print(name, kind, outcome,
                      python[name] if py else "", rust[name] if rs else "", sep="\t", file=f)
    print("PASS 121 reconstructed + 97 fixed map + 780 generated map + 64 profile cases")
    print("Profile outcomes: 49 valid, 3 NaNs outside the profile, 12 invalid chains")
    print("Map outcomes: 303 valid, 561 duplicates, 13 other invalid")


if __name__ == "__main__":
    main()
