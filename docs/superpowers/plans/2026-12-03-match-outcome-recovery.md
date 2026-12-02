# Match outcome recovery implementation plan

The user authorized fixing the reviewed unclassified-match problem and the existing automatic-release workflow. Implement natively and obtain one fresh read-only final review. Keep private screenshots outside this public source repository.

## Evidence and intended behavior

The private archives were downloaded and checked against their SHA-256 and PNG manifests. `/workspace/diagnostics-review/2026-12-03/reviewed.json` contains 100 privately reviewed screenshots: 77 lobby and 23 season-result screens. Of the lobby images, 75 show a latest result tile; two contain an empty new-season strip. Expected outcomes stay in the private review file. The current detector recognizes the 77 as `click_1`, the 23 as `tier_result`, and none as reward screens. Manager fallback paths call `_record_match(None, image)` and therefore discard the visible outcome.

Read the selected lobby's static header and a contiguous strip of validated 승/무/패 glyphs and matching tile colors. Return the last occupied tile only; reject empty, partial, interrupted or unrelated screens. Preserve unknown scores rather than inventing 1:0/0:0 values. The manager's existing match lifecycle, limits, parking logic and notifications continue to own whether a match is counted.

On startup, repair saved unclassified rows only when their local PNGs give this explicit evidence and aggregate unclassified totals can accommodate the correction. Keep Count unchanged, update the matching daily/total W/D/L buckets and leave the execution session empty. Back up the pre-repair stats and CSV. Commit correction receipts with aggregate changes in one atomic stats write, then reconcile CSV rows; an interrupted CSV write resumes without decrementing unclassified twice. Preserve receipts on subsequent normal matches. Leave unsupported/missing evidence unclassified.

Capture a verified game frame before an unfinished match's generic confirm/next action. Persist one bounded current evidence file and retain a same-match memory copy. If a later lobby/season fallback has no readable outcome, use a fresh pre-confirm capture for its unclassified sample; clear the candidate on pauses, connection errors, new matches and completed registration. Do not infer a final score from a generic confirmation image.

Release Python 3.4.4 through the existing feed after tests, a private 100-image replay, package checks and updater preservation checks.

## Steps

- [x] Add failing tests for explicit-outcome registration, glyph/scene validation, startup recovery, two-write interruption, repeat startup, count/notification guards and pre-confirm evidence.
- [x] Add anonymized UI glyph masks to `manager_patterns.py` and implement `read_lobby_result(reference_frame)` in `manager_vision.py`.
- [x] Extend `MatchStats.register` with a validated optional outcome. Implement guarded, backed-up, journaled startup recovery and CSV reconciliation.
- [x] Use the lobby reader in missed-result paths and retain fresh pre-confirm evidence for unresolved results.
- [x] Run targeted tests and replay all 100 private originals (plus representative scaled images); demand 75 exact matches and 25 conservative unknowns.
- [x] Obtain one independent read-only review, address material findings with regression tests, and run the affected/full suites.
- [x] Build 3.4.4 and validate previous updater preserves credentials/statistics/pending transfers.
- [x] Publish and verify the public feed and full archive hash.

## Review focus

- False outcomes from colored rectangles, corrupt glyphs, wrong screens or noncontiguous tiles.
- Double recovery after a CSV write failure, restart or a subsequent normal match.
- Daily and total counters disagreeing with the CSV; Count must never change during recovery.
- Stale or non-game pre-confirm screenshots being reused for another match.
- Private captures or credentials entering the public release/source tree.

## Verification

- Full Python suite: 161 tests ran, 3 environment/platform skips, no failures. Coach reader: 7 passed. No native Windows game session was run here.
- All 100 private originals matched their reviewed expectations: 75 explicit outcomes and 25 conservative unknowns. Ten representative scaled real captures passed. A replay using original file ordinals and an ordinal-consistent synthetic aggregate repaired 75 rows, preserved Count, survived repeat startup and primary-file corruption, and exported only the 25 unresolved records.
- Static masks include multiple observed subpixel rasterizations; color alone never selects an outcome. Empty slots are checked over their interior so a covered swatch cannot hide a later result.
- One independent read-only final review identified five material issues. Each was reproduced before its fix: interrupted corrected-backup sync, future CSV ordinals outside a loaded backup, non-atomic original snapshots, partially obscured last tiles, and oversized PNG headers. Targeted regressions and the full suite pass after fixes.
- Original snapshots are published atomically as a checksum-named pair and verified before reuse. Correction receipts must be present in the durable backup before CSV reconciliation, including retry after interruption. Candidate total/day ordinals must fit the loaded snapshot.
- The actual updater extracted from 3.4.3 installed the new ZIP while preserving ten personal settings, statistics, diagnostic, backup and pending-transfer files and the previous runtime. Package CRC, SHA-256 and packaged-source equality passed. Private full captures, saved stats and credentials are absent from the archive.
- Archive SHA-256: `22281c2f797b92f500baedbd2a73ecf92c3861a6eb2b2b5872a4d6c9cd92dfa3` (86,207,743 bytes).
- Published to `main` and then fetched the live public update feed and entire ZIP. Feed version 3.4.4, byte length and SHA-256 matched the verified local build.
