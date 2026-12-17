# Changelog

## [Unreleased]

<a id="thay-đổi"></a>
<a id="change"></a>
### Changed

- Discover versions from both current headings and Google's official archive inventory, combined with GitHub Releases for publish/doctor/dry-run. Historical versions such as 7.2.0 are checked against all 15 modules. Reject archive links with incorrect host/path/fragment/version or missing inventory before processing assets. The saved HTML fixture checks all 148 versions in its snapshot without limiting the live version count.
- Use the UPM runbook at the approved revision to run doctor, download dist and compare served checksums. Index status `COMPLETE` does not establish that old dist bytes are intact because Index skips served versions.
- Verify the handoff of all 15 modules to their unique owner in consumer main's `sources.json` before any writes. Missing Dynamic Links/Instance ID or an incorrect owner fails preflight.
- Cache Releases and assets by version across the full inventory. Paginate once and refresh after creation/upload to continue verifying uploaded status, size, identity and digest.
- Report reset/retry-after, exit 1 and `unprocessed` on quota failures. Stop at the first rate error and save the verified checkpoint in the workflow for resumption. Reject checkpoint entries with changed asset metadata. Download bytes when the API digest is absent. Doctor always downloads them again.

- Backfill the historical Dynamic Links and Instance ID UPM modules across all versions. Validate available source tarballs without changing their bytes and record each module/version's HTTP 404 separately. Check inventory with independent expectation lists and fixtures containing manifests/dependencies for historical modules.
- Use producer contract G05 to validate archive/name/version/path/dependencies/budget and provenance before upload. Download the asset again to verify status/size/SHA-256. Never clobber existing assets.
- Report status, stderr and rate headers with bounded GET attempts. Only a confirmed HTTP 404 means a source is missing or a Release does not exist.
- Provide receipt/summary checkpoints and exit 1 for partial failures. Complete valid modules even when others fail. Invalid source schemas and all-404 inventories must not produce successful runs.
- Record conditional Index request status based on token availability. Warn when the token is absent or dispatch fails. Document Firebase/Unity family requirements without promising an indexing time.
- Verify pin/bootstrap, the offline suite and fixtures on Windows/Linux. Preserve workflow diagnostics when the producer fails.

- Use Firebase budgets of 384 MiB compressed, 1 GiB per file, 1,280 MiB total decompressed and 20,000 members. Record the effective profile in receipts. Firebase app 13.17.0 native binaries exceed RiseOn tooling's default 32 MiB/file limit.

<a id="nâng-cấp"></a>
### Upgrade

Python callers must replace parameterless `versions()` and the old `fetch/gh` interface with `mirror.packages(http, github)` and Package/Provenance/ReadResult. Callbacks return ReadResult, with data=None only for HTTP 404. The old API functions are removed without shims.

Prepare tooling with bootstrap.py, verify the pin before installing requirements and inspect doctor/dry-run receipts before publishing. CLI callers can use --receipt/--summary to change output paths. This repository has no package.json version to increment. Firebase tarballs retain Google's versions and bytes.

GitHub adapter callers must add the `refresh` keyword parameter to `release(version, refresh=False)` so the producer can refresh its cache after writes. Retain `mirror-verified.json` between CLI runs or pass `--checkpoint`. Per-run diagnostic receipts are separate from the verified checkpoint. The workflow cache contains verification results only, never vendor tarballs.
