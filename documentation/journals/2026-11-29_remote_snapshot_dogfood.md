# 2026-11-29 Remote evidence for improvements 70 and 72

## Summary

At the owner's request, a remote role read the committed Factory snapshot and
the Pending backlog from a Git clone of `main`, using only read-only commands.
The role was a Claude Code cloud session with no access to the Factory host.

| Row | What this records | What stays open |
| --- | --- | --- |
| improvements.md #70 | Part 2: an equivalent Git clone shows the snapshot's status and the Pending preview, and the tip matches the committed file. Part 3: one remote validate dry-run on one Pending row, recorded in Git | Part 1: that the snapshot was published from the host checkout on tallgeese, which only the owner can confirm |
| improvements.md #72 | The recorded dry-run its row lists as open: row 70 has one identity in the backlog file, the Pending preview and the validation evidence | The same id in Board's preview, or a Pending projection inside the snapshot |
| improvements.md #74 | Nothing | The live before and after tip proof on the host supervisor |

Nothing was published, admitted or claimed. No supervisor lock was taken, no
campaign was started and no `owner_direction` was written.

Reading the snapshot in a shallow clone also exposed a reader defect: the
clone's boundary commit was reported as the tip. That is issues.md #43, fixed
in the same change as this record.

## Clone

* `main` at `3f671d13075405e11a654f97f2a55b90a3c7ec4f`.
* The first clone was shallow; its history started at `cafca95`. The values
  below come from the same clone after `git fetch --unshallow`.

## Snapshot status from a Git clone (#70 part 2)

`howlplane factory snapshot --json` exits 1, because the snapshot is not fresh.

| Field | Value |
| --- | --- |
| `freshness` | `STALE`: published 2026-09-29T20:52:57Z, fresh window 1800 s |
| `snapshot.state` | `stopped`, `stopped_reason` `operator_stop`, `owner_required` true |
| `path` | `factory/status/remote-snapshot.json` |
| `tip_sha` | `6276da3daa27a273a6f38ed666e4474ff5579339` |
| `head_sha` | `3f671d13075405e11a654f97f2a55b90a3c7ec4f` |

The tip matches the committed file:

* `git log -1 --format=%H -- factory/status/remote-snapshot.json` names the
  same commit: `6276da3d`, "chore(factory): publish HOWL-011
  remote-snapshot (#125)", 2026-09-29.
* The file's sha256 is
  `21d3b96e260316411e5f2cb815a462da3d478e84b9e413867cf1c107b60a9820` at that
  commit, at HEAD and on disk.

In the shallow clone, before the fix in issues.md #43, the reader reported
`tip_sha` `cafca9513be15ff7347170cc14caf737609287ea` instead: the commit where
that clone's history starts.

## Pending preview (#70 part 2, #72)

`howlplane factory pending --json` read `issues.md` and `improvements.md` and
excluded no row.

| Rank | `item_id` | `source_file` | `task_id` | Score |
| --- | --- | --- | --- | --- |
| 1 | 70 | `improvements.md` | `HOWLFRAM-IMP-70` | 4.0 |
| 2 | 72 | `improvements.md` | `HOWLFRAM-IMP-72` | 2.0 |
| 3 | 74 | `improvements.md` | `HOWLFRAM-IMP-74` | 1.0 |

## Validate dry-run (#70 part 3, #72)

`howlplane factory pending --validate 70 --recorded-by claude-code-cloud-session --json`
on the rank 1 row:

```json
{
  "schema": "howlplane.backlog.validation/v1",
  "item_id": "70",
  "found": true,
  "task_id": "HOWLFRAM-IMP-70",
  "source_file": "improvements.md",
  "admittable": true,
  "reason": null,
  "has_detail_section": true,
  "detail_sha256": "b6ab9638503e5e9a81a6414d6fb54026d2d790f6cadf5ade646ce5a02c2f8f9d",
  "recorded_by": "claude-code-cloud-session",
  "repo_head": "3f671d13075405e11a654f97f2a55b90a3c7ec4f"
}
```

Row 70 has one identity in all three places: `item_id` 70 in
`improvements.md`, task id `HOWLFRAM-IMP-70`. `recorded_by` names a role, not
a person.

## Rebuilding this record from Git

```bash
git fetch --unshallow    # only in a shallow clone
git checkout 3f671d13075405e11a654f97f2a55b90a3c7ec4f
howlplane factory snapshot --json
howlplane factory pending --json
howlplane factory pending --validate 70 --recorded-by claude-code-cloud-session --json
```

* The snapshot command gives the same `path`, `tip_sha` and `head_sha`. Its
  `freshness` and `age_seconds` depend on the reader's clock.
* The pending and validate output is identical.
* This change adds a dated note to row 70, so `detail_sha256` differs at
  later commits. Rebuild at the commit above.

## Notes

* Every task id carries the `HOWLFRAM-` prefix, whatever the repository
  (`BacklogItem.task_id`, documented as a stable id). This is known:
  `work_item_fingerprint` in `factory/work_item.py` keeps the repository in
  the Factory's identity because two repositories can produce the same task
  id. In this contract the row identity is `item_id` plus `source_file`, so
  the prefix was left unchanged.
