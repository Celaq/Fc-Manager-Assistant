# GitHub diagnostics

Upload locally saved unclassified match screenshots and their matching CSV rows from the Windows Python program, so an authorized Codex session can download and inspect them without attachments in chat.

Use a dedicated private GitHub repository. Public repositories are rejected before creating a release or uploading any file. A repository-scoped token is entered once in the program and protected with the existing Windows DPAPI helper, in a separate settings file. Never distribute the cloud environment's GitHub credential.

The program snapshots complete CSV rows, includes only existing unclassified PNGs referenced by those rows, and exports a deterministic ZIP containing filtered CSV, PNGs and a checksum manifest. Exclude settings, tokens, unrelated files and logs. Limit a batch to 100 screenshots / 48 MiB of PNG data; retain all originals and the generated ZIP. Ignore unsafe paths and symlinks. A receipt skips already uploaded identical screenshots; failed transfers remain eligible.

GitHub REST creates one release per deterministic batch, with an ASCII asset name derived from its SHA-256. Repeated attempts reuse that release and matching complete asset. Save the receipt only after confirmed upload. A background worker handles both connection tests and transfers; Tk remains responsive and duplicate jobs are rejected. Network and permission errors are shown without credential values. Existing Discord and match automation behavior is preserved.

Approaches considered: posting to Discord needs changes to the Mac relay and still lacks a read connection; committing ZIPs grows source history; private Release assets provide a direct download route. The user chose the GitHub route and delegated setup. Implementation details above are builder decisions within that route.

External prerequisites remain real: the current GitHub integration can read the source repository but refused creation of a new private repository with HTTP 403. Complete independent development and tests, and report any remaining account action precisely. An authenticated API call now works; do not treat an old network denial as current evidence.

Release as Python 3.4.3, with the existing update channel and personal data preserved. Verify targeted tests, existing regression tests, a real API round trip using synthetic data when permitted, the Windows ZIP and feed.
