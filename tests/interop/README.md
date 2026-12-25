# Python and Rust wire interoperability

This is a **reconstruction** of the November 2026 comparison for version
0.3.0. The [release notes](https://github.com/jemsbhai/cborld-ex/blob/9e664e90cbe53bd234b4bd246116e9d4ecd7f517/CHANGELOG.md)
describe the coverage. Neither repository retained the complete original
runner or case list. The TSV preserves the surviving evidence and labels
the choices made to complete the matrix. Its order has no historical significance.

## Running the suite

From either checkout with sibling directories named `cbor-ld-ex` and
`cborld-ex`, use Python 3.12 with cbor2 6.1.4 or later and a Rust toolchain
with Cargo. The paired check reads sources directly. A temporary Cargo
project builds the Rust probe with the project's locked dependencies.

```text
python tests/interop/build_vectors.py --check
python tests/interop/check.py --python ../cbor-ld-ex --rust ../cborld-ex
```

For a single checkout use `--python .` or `--rust .` alone. Add
`--results results.tsv` to record each result. A dash in an output column
means an expected rejection during encoding, decoding or verification. An empty column denotes
an implementation outside that run. The checked-in examples also run via
pytest and the default Cargo test suite. Use normal Python assertion mode.

## Reconstruction sources

| Origin column | Count | Evidence |
|---|---:|---|
| quantizer | 8 | [D1 and D2](https://github.com/jemsbhai/cborld-ex/blob/9e664e90cbe53bd234b4bd246116e9d4ecd7f517/src/opinion.rs#L1053) preserve names, quantizer inputs and results. A compliant, undelegated Tier 1 header was added for the document checks. |
| named | 5 | [Tier 1 float and delta tests](https://github.com/jemsbhai/cborld-ex/blob/9e664e90cbe53bd234b4bd246116e9d4ecd7f517/src/annotation.rs#L914) preserve names and annotation bytes. |
| vectors | 5 | [Multinomial tests](https://github.com/jemsbhai/cborld-ex/blob/9e664e90cbe53bd234b4bd246116e9d4ecd7f517/src/opinion.rs#L1308) credit vectors.json. The IDs here follow the Rust test names. |
| prior | 2 | [Earlier Python interop examples](https://github.com/jemsbhai/cborld-ex/blob/9e664e90cbe53bd234b4bd246116e9d4ecd7f517/src/annotation.rs#L783) have exact bytes. Membership in the November run is unknown. |
| reconstructed | 101 | 75 tier and opinion combinations, 14 temporal or trigger cases, 12 additional multinomial cases. |

`build_vectors.py` uses only the Python standard library. It derives
expected bytes from the wire layout and compares the surviving known
answers. CI reads the reviewed TSV and fails if regeneration differs.
Review changes to the generator and both copies of each TSV together.

## Case format

Each tab-separated row supplies the case ID, source class, tier, status,
delegation flag, precision, tier metadata, opinion, temporal data, trigger
list and expected payload hex. A dash marks an absent field. Numbers are
decimal. Status, operator and decay codes use the project's definitions.

- The 104 annotations cover tiers 1, 2 and 3, with 44, 30 and 30 rows
  respectively. Tier 2 metadata lists operator, reasoning context, context
  version, depth and source count. Tier 3 uses operator, context and depth
  with the optional header flags clear.
- For precision 8, 16 or 32 the opinion lists belief, disbelief, uncertainty
  and base rate. Mode `d` carries two signed deltas. A temporal block lists
  decay code and encoded half-life. Each trigger lists type and parameter.
  Vertical bars separate triggers. The 14 extension cases are part of
  the 104 annotations.
- Tier `M` exercises 17 standalone multinomial payloads. Vertical bars
  separate beliefs, uncertainty and base rates. Commas separate components.
  The public payload APIs support this comparison independently of any
  document-level multinomial representation.
- Each annotation also travels through the document codec using the fixed
  data field `{"v": 1}`. This additional envelope makes loss of extension
  bytes visible. The separate profiles below test document float width
  and standalone provenance. Multinomial rows exchange raw packed payloads.
  Encoders start from logical inputs. Decoders check semantic fields,
  including derived components, and must reproduce the incoming bytes.

## Additional map checks

The independent map corpus contains 97 fixed messages in
`tests/rfc8949-map-keys.tsv`. The deterministic sweep in `map_vectors.py`
adds 780. Each implementation verifies 303 accepted messages, 561 duplicate
or registry collisions and 13 other invalid messages. Only valid results
can be transferred in both directions. Expanded data is re-encoded without
a registry. The paired check requires matching input fixtures and verifies
424 byte exchanges in each direction across both groups.

## Optional wire profiles

The 64 cases below are a separate addition to the reconstructed suite.
Together the runner checks 1,062 cases on each side and exchanges 473
accepted byte strings in each direction.

### Document floats

Use `codec.encode_preferred(doc, annotation, registry)` in Python and
`codec::encode_preferred(&doc, &annotation, registry)` in Rust. Both retain
the existing decoder. The profile selects the shortest binary16, binary32
or binary64 representation that preserves the exact value and signed zero.
It keeps infinities and integral-valued floats as floats. It rejects NaNs
on write because sign and payload handling differ. Legacy `encode` still
uses each library's defaults. For example, a document value of 1.5 retains
`fb3ff8000000000000` in Python and `f93e00` in Rust by default. Both
preferred writers emit `f93e00`.

This follows [RFC 8949 §4.1](https://www.rfc-editor.org/rfc/rfc8949.html#section-4.1)
for float width. Excluding NaNs is a local interoperability choice. Use
the same map order, registry and other field encodings at both ends.
The profile preserves packed annotation bytes, including float32 opinions.
It does not define general deterministic CBOR or imply that all nonfinite
values are accepted by a JSON-LD processor.

`float-width.tsv` records 28 binary64 inputs as bits, the two frozen legacy
documents and the expected preferred document. A dash means the preferred
writer rejects the value. Both decoders read both historical outputs.
Separate native tests cover nested maps, arrays, tags, registry keys and
a float32 annotation in one document.

### Standalone provenance

Agree on one representation before exchanging chains. For the linked
profile specify the grade. For compact specify both `t` and `hardened`.
The byte streams have no reliable format discriminator. Both support
0 through 255 entries and store the three opinion fields at Q8.

| Wire representation | Python module | Rust module | What the receiver needs |
|---|---|---|---|
| Linked block | `cbor_ld_ex.linked` | `security::linked` | Standard or audit grade |
| Raw linked entries | `cbor_ld_ex.linked` | `security::linked` | Grade and entry count |
| Compact chain | `cbor_ld_ex.compact` | `security::compact` | `t` from 1 to 7 and digest choice |

**Linked.** Each entry stores an absolute uint32 timestamp and the previous
fixed entry's digest (8 or 16 bytes). The first link is all zeros. Use
`link_entries` only when creating a chain. Python returns new entries and
Rust updates a mutable slice. Use `encode_block` and `decode_block` for a
one-byte count, 16- or 24-byte entries and an MSB-first trailer of three
bits per flagged entry. Use `encode_chain` and `decode_chain` for raw
entries with no count or trailer. The raw writer rejects nonzero residuals.
A present correction of 000 differs from an absent correction.

The reader preserves supplied links. Call `verify_chain` after decoding.
A link covers the preceding fixed entry including its flag. The count,
separate correction bits and final entry are outside that link coverage.
Use an authenticated outer channel when those properties matter.

**Compact.** The header carries a uint32 base time and one-byte count.
Each six-byte entry stores the source precision and a uint16 offset.
The low bit participates in precision here. It acts as a correction flag
in the linked format. The final 2t syndrome bytes precede an optional
eight-byte digest. Python exposes `encode_compact_chain` and
`decode_compact_chain`. Rust exposes `encode_chain` and `decode_chain`
in `security::compact`. Both verify the selected checks on read by default.
Python's explicit `verify=False` is for inspection only. The unkeyed checks
cannot authenticate a sender.

The Rust modules require `alloc`. Link creation, link verification and
hardened compact chains also require `digest`. The document codec uses
`std`. Existing APIs and bare-metal features retain their original behavior.

No conversion occurs between formats. Such a conversion would require a
new time base, a decision about correction and precision metadata, and
regeneration of integrity data. The document API still does not assemble
inline Tier 3 chains. Formal model §5.1 describes variable-precision inline
entries with a different field order from the fixed linked layouts in
§§4.7.5 and 9.4. The legacy headers also leave byte 3 reserved. This
patch makes no new assignment to those bytes.

`provenance.tsv` contains 24 cases frozen from the Python linked and Rust
compact writers. Each row gives the profile, t, base time, ordered entries
and hex. Each pipe-separated entry lists tier, operator, precision, belief,
disbelief, base rate, time and correction. Time is absolute for linked and
relative for compact. A dash means absent. `provenance-invalid.tsv`
contains 12 rejection cases, including wrong framing, padding, links,
grade, precision, syndrome and digest. The runner checks the error class
or first failing link index.

## CI rollout

Both repositories run their own checks on push, pull request and manual
dispatch. Each job first tests the local checkout against the independent
reference, then checks out the companion repository and exchanges bytes.
The matrix uses Python 3.12 with cbor2 6.1.4 and 6.3.0, and Rust 1.101.0.
The existing Rust feature and portability jobs remain in place.

For the first landing, automatic runs with the exact pre-change November
companion commit run the 1,062 local cases and explicitly report that the
paired check is pending. Any other missing or divergent companion fixture
fails. A manual dispatch always requires the pair and accepts a companion
branch, tag or commit through `peer_ref`. A commit SHA makes reruns
reproducible. After both changes land, automatic jobs use the peer's
master branch and record the resolved commit.
