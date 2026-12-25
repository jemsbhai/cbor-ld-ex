# Changelog

## 0.4.0

### Compatibility

- The minimum cbor2 version is now 6.1.4. Python remains at 3.10 or later
  in the 3.x series, and jsonld-ex remains at 0.7.0 or later.
- Pass one CBOR item per document or standalone tag call. Split a sequence
  into individual items before decoding.
- Data maps now reject duplicate keys recursively, including equivalent
  integer and bignum keys. Leading zero bytes and empty magnitudes are
  accepted. Use integers or text for portable keys. Python rejects NaN in
  keys and collisions that its dictionary representation cannot preserve.
- Context registries require text names and integer codes. Code 60100 is
  reserved. Compression and expansion reject collisions.
- The annotation entry requires integer key 60100 and tag 60100 around a
  byte string. The opinion flag and payload must agree. Truncated opinions
  and extensions raise a value error.

### Additions

- Choose `codec.encode_preferred` to write document floats at the shortest
  exact width. It preserves signed zero and rejects NaN. The ordinary writer
  retains its existing float behavior. This option does not sort maps.
- Choose `cbor_ld_ex.linked` or `cbor_ld_ex.compact` for standalone provenance.
  Both parties must select the same format and parameters. Verify linked
  chains explicitly with `verify_chain`. Inline Tier 3 layout is unchanged.
- The interoperability workflow checks reconstructed document cases, map
  validation and optional profiles. The repository model clarifies integer
  identity, map validation and the conversion required for CBOR-LD export.
