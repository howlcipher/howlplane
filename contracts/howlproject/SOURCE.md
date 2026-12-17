# Vendored HowlProject roadmap contract

Byte-for-byte copies of the schemas and CLI fixtures that HowlProject publishes
for `howlplane roadmap`.

**Source repository:** https://github.com/howlcipher/howlproject (private)
**Pinned commit:** `fd6fb03bbd696dd56f76b50e5197dcd92d5d500b`
**Source paths:** `contracts/*.schema.json` and `contracts/fixtures/*.json`
**Vendored:** 2026-12-17

The pinned commit is the merge of HowlProject pull request 27 on `main`.

HowlProject is private, so this repository's hosted CI cannot fetch it to check
for drift. HowlProject's `tests/acceptance-consumer.py` compares these copies
with its own when it is given a HowlPlane checkout.
