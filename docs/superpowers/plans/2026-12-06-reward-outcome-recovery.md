# Reward outcome recovery

The user authorized reviewing the new private diagnostics, fixing classification and publishing the automatic update. Keep original screenshots and record-specific labels outside this public repository. Implement natively; obtain one independent read-only final review before publication.

## Evidence and scope

The new archive and all PNG hashes were verified. The installed version is 3.4.4. Private review identifies a reward-summary variant containing an explicit per-match 0/1/3-point row, plus transition and season-summary screens that do not establish an individual outcome. Existing score-only recognition misses the faded score digits. Existing generic confirmations can advance while the result panel is still appearing.

Recognize the selected reward tab and official-match row before reading the points label, digit and suffix. Require a complete, unambiguous 0/1/3 glyph; cross-check any readable score. Reject conflicting evidence and keep missing scores unknown. Wait briefly before an unfinished match's generic confirmation so the reward panel can settle. Keep the established match lifecycle, count limits, parking safeguards and notifications.

Use the same anchored reward reader for live sampling, fresh same-match pre-confirm evidence and saved unclassified recovery. Preserve better explicit evidence across subsequent transition frames. Extend the existing backed-up, journaled recovery transaction without changing Count or reapplying receipts.

## Steps

- [x] Add failing regressions for reward glyphs, anchors, conflicts, scaling, live result sampling, settlement waits and restart recovery.
- [x] Implement the narrow vision/manager/recovery changes.
- [x] Replay both private corpora, including negative scenes and resized captures; verify startup repair and repeated startup.
- [x] Run affected and full suites; obtain independent review and fix material findings.
- [x] Build 3.4.5; verify ZIP/source checks and preservation with the actual 3.4.4 updater.
- [x] Publish and verify the live public feed and full ZIP checksum.

## Verification and final review

- New vision and flow regressions were observed failing before implementation. Full suite: 177 tests ran, 3 platform/environment skips, no failures. Coach reader: 7 passed. Targeted manager/recovery suite: 72 passed.
- Both private corpora matched all reviewed expectations: 149 originals, including all new reward positives and transition/season negatives. All 54 representative scaled captures passed. All 25 new readable reward originals also passed real `Manager.tick` replay with one count, one Next input and the configured limit.
- Startup recovery used the original CSV ordinals with an ordinal-consistent synthetic aggregate because no actual stats file was uploaded. It preserved total and daily Count, left the current execution session empty, survived repeated startup and primary-file corruption, and excluded corrected rows from subsequent GitHub export.
- One independent read-only reviewer reproduced four material live-flow problems. Each was reproduced by failing regression tests and fixed in one pass: a cached reward conflicting with a later legacy score during parking; a reward/lobby disagreement; generic confirmation waits that expired across gaps or restarted between button variants; and loss of the only readable frame during live sampling.
- Conflicting sources produce an unclassified sample carrying a PNG text marker with the conflicting readings. The original pixels stay available and startup recovery skips that marked sample. This preserves the existing transactional stats/CSV format. A single otherwise valid screenshot cannot resolve a conflict with another source.
- Generic button variants share one deadline during continuous detection; disappearance, other screens, pauses and successful input clear it. Live sampling retains the best fresh same-match evidence, including a readable frame followed by unreadable frames.
- Final ruling: native Windows game timing remains a user-PC verification limit because no live FC Online session is available here. Automated image and event-loop replays establish classification and control flow; actual transitions may differ.
- Built the portable 3.4.5 ZIP and verified CRC, SHA-256 and equality of packaged Python source. The actual updater extracted from 3.4.4 installed it while preserving eleven personal settings, credentials, statistics, repair snapshots and pending-transfer files, the prior runtime and the stable launcher. No private full captures or saved user settings are packaged.
- Archive SHA-256: `e967feed53d6f38d071b849aafe3ae181d284ed27e920cb816e5a913af226b23` (86,209,468 bytes).
- Published implementation commit `822d7fc` to `main`. Fetched the exact public update-feed URL and streamed the entire public ZIP; version 3.4.5, byte length and SHA-256 matched the verified local build.
