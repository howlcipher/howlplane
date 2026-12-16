# Vendored HowlProject roadmap contract

Byte-for-byte copies of the schemas and CLI fixtures that HowlProject publishes
for `howlplane roadmap`.

**Source repository:** https://github.com/howlcipher/howlproject (private)
**Pinned commit:** `e9b618e89c1833e8855855c6ba04a012ea2a4272`
**Source paths:** `contracts/*.schema.json` and `contracts/fixtures/*.json`
**Vendored:** 2026-12-16

The pinned commit is a reviewed candidate that is not on HowlProject's `main`
yet. Replace it with the merged commit before this copy is merged.

HowlProject is private, so this repository's hosted CI cannot fetch it to check
for drift. HowlProject's `tests/acceptance-consumer.py` compares these copies
with its own when it is given a HowlPlane checkout.
