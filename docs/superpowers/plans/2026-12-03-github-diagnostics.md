# GitHub diagnostics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Send unclassified samples to private GitHub Release assets from one program button.

**Architecture:** A focused module owns deterministic export, a bounded GitHub client and encrypted settings/receipts. A small Tk panel uses its background service; Desktop owns shutdown and update exclusion.

**Tech Stack:** Python 3.12, standard-library ZIP/CSV/HTTPS/threading, Tk, existing Windows DPAPI helpers.

**Spec:** `docs/superpowers/specs/2026-12-03-github-diagnostics-design.md`

## Global Constraints

- Only private repositories; no cloud credential in the Windows package.
- Only unclassified PNGs and matching CSV rows; originals remain untouched.
- At most 100 samples / 48 MiB of image data per batch.
- Save success receipts after verified upload; retry without duplicate assets.
- Background network work, polite Korean UI, release version 3.4.3.

## Review Focus

- Unsafe CSV paths, symlink files and incomplete appended rows must not include arbitrary data.
- A repository becoming public must prevent subsequent uploads.
- Timeouts after a completed upload must allow a retry without duplicated data.
- Corrupt saved settings or receipt-write failure must not silently mark data sent.
- Closing or updating during a transfer must not lose local samples or expose a token.

### Task 1: Export, API and background service

**Files:** Create `fc_manager/github_diagnostics.py`, `tests/test_github_diagnostics.py`.

**Interfaces:** `build_bundle(diagnostic, sent) -> Bundle`; `GitHubAPI(token).verify_private(repository)` and `.upload(repository, bundle) -> url`; `GitHubDiagnostics(data, log)` exposes `repository`, `status`, `busy`, `configure(repository, token)`, `upload()`, `close()`.

- [x] Write tests for filtered deterministic ZIP, limits, traversal/symlinks, partial CSV rows, encrypted settings, public-repository rejection, verified receipts and retries.
- [x] Run `python -B -m unittest discover -s tests -p test_github_diagnostics.py`; confirm the missing feature fails.
- [x] Implement the module and make the targeted tests pass.

### Task 2: Desktop UI and release

**Files:** Create `fc_manager/github_ui.py`; modify `fc_manager/app.py`, `tests/test_desktop.py`, `fc_manager/__init__.py`, `README.md`, update feed and new release ZIP.

**Interfaces:** `build_github_tab(parent, service)` uses Task 1 service. Desktop initializes and closes it, prevents installation during a transfer and provides an upload button in the stats tab.

- [x] Add and run a failing Desktop test for upload/update exclusion and visible entry points.
- [x] Implement settings, upload/status controls and Desktop integration.
- [x] Run targeted and regression suites; exercise the actual GUI when a display is available.
- [x] Verify available GitHub permissions and attempt a synthetic API upload/download round trip; record external blockers without changing privacy requirements.
- [x] Build and inspect Windows 3.4.3; validate updater preserves personal settings and diagnostics.
- [x] Publish via the existing authorized channel.

## Evidence and remaining account setup

- Native execution plus one independent final read-only review. Review defects were reproduced and fixed for persistent pending batches across new matches/version changes, empty GitHub starter recovery, redirected roots/Windows junctions, malformed settings, two-way updater exclusion and edited upload destinations. The CSV fixture tests now use eligible PNG names and an existing partial-row PNG.
- 136 Python tests ran with 3 environment/platform skips; 7 coach tests passed. Native Tk was unavailable; callback/widget-state tests and Desktop integration tests covered the new UI behavior.
- Windows ZIP integrity, source inclusion and SHA-256 passed. The actual updater extracted from 3.4.2 installed 3.4.3 while preserving six personal settings/statistics/pending files and the previous runtime.
- Published source and the 86,203,016-byte Windows ZIP to `main`. Downloaded the public update feed and the entire public ZIP again; version 3.4.3 and SHA-256 `323d6e245d43f8b455bac0d304072ea803df80fa6c2abc38430c12ff7a02f9ce` matched.
- Authenticated GitHub identity and existing repository API access worked. Creating the requested private repository returned HTTP 403, `Resource not accessible by integration`.
- A synthetic draft release could be created and deleted, but binary upload was blocked at the cloud proxy for `uploads.github.com` (CONNECT 403). The temporary draft was removed; no user diagnostics were sent.
- Saved the reusable environment network draft with `api.github.com` and `uploads.github.com`, preserving preset domains. Draft revision 2 confirms persistence; runtime application and publication still require the environment's review/save controls.
- End-to-end private-repository transfer remains blocked until the owner creates/authorizes the private repository, provides the Windows program its repository-scoped token, and applies the required cloud network settings. No credential was copied from the cloud into the package.
- Deferred minor: strict validation of the CSV timestamp format. The exporter forwards the time field from the matching local match record; it never reads unrelated logs or settings.
