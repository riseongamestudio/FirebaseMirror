# Firebase Mirror

This repository mirrors Google's Firebase Unity UPM tarballs for [RiseOn UPM](https://github.com/riseongamestudio/upm) indexing. Unity users receive Google's original bytes. The mirror does not modify source, manifests, licenses or notices in the archives.

<a id="người-dùng-unity"></a>
## Unity users

Choose one Firebase version for all modules in a project. The mirror combines all stable versions from the [Unity release notes](https://firebase.google.com/support/release-notes/unity) and [Firebase Unity SDK releases](https://github.com/firebase/firebase-unity-sdk/releases). Discovery is not limited to the latest release or a minimum version. Each version has a Release with a `<package-name>-<version>.tgz` asset for each module whose tarball is available. An HTTP 404 for one module does not exclude the others.

The adapter checks all versions against the 15 modules in `mirror.MODULES`: app, analytics, app-check, auth, crashlytics, database, dynamic-links, firebaseai, firestore, functions, installations, instance-id, messaging, remote-config and storage. Maintainers retain historical UPM modules such as Dynamic Links and Instance ID even after newer SDKs remove them. When adding modules, compare release notes and packaging scripts from older SDK versions too. These are candidates, not a guarantee that every module exists in every version. A downloadable tarball does not imply that a discontinued module or service remains usable.

RiseOn projects require Unity 6000.7.0f1 or newer. The table below records Google's historical Firebase requirements and does not lower that minimum. Check the [release notes](https://firebase.google.com/support/release-notes/unity) for the selected Firebase family before upgrading.

| Firebase family | Minimum Unity version announced by Google |
|---|---|
| 14.x | Unity 2022 LTS (2022.3), from 14.0.0 |
| 13.x | Unity 2021, from 13.0.0 |
| 12.x | Unity 2020, from 12.0.0 |
| Older | Check the requirements for the specific release in the release notes |

For Apple and Android builds, also check that release's SDK, Xcode, deployment target and API requirements. The mirror does not certify Firebase behavior on devices.

Add these two registries to `Packages/manifest.json`, then declare versioned dependencies. OpenUPM supplies EDM4U and related dependencies. The more specific `com.google.firebase` scope routes Firebase packages to RiseOn.

```json
"scopedRegistries": [
  {
    "name": "RiseOn",
    "url": "https://upm.riseongamestudio.com",
    "scopes": [ "com.riseon", "com.google.firebase", "appsflyer-unity-plugin" ]
  },
  {
    "name": "OpenUPM",
    "url": "https://package.openupm.com",
    "scopes": [ "com.cysharp", "com.annulusgames", "com.google" ]
  }
]
```

Add these example entries to the `dependencies` object. Projects that already declare the registries only need the package entries.

```json
"com.google.firebase.analytics": "13.17.0",
"com.google.firebase.remote-config": "13.17.0"
```

<a id="người-vận-hành-mirror"></a>
<a id="mirror-operator"></a>
## Mirror operators

The `Mirror` workflow runs daily or through Actions > Mirror > Run workflow. Runs are serialized and have a 60-minute limit. The repository maintainer grants `contents: write` through `github.token` to create Releases and upload assets in this repository. Before writing, the producer discovers the full inventory and reads `sources.json` from the UPM consumer's public main branch. All 15 modules must have FirebaseMirror as their unique owner. The registry maintainer must publish the approved consumer mapping before authorizing producer publication. A local mapping does not satisfy preflight. The producer validates archives with the pinned UPM validator and uploads only missing assets. It downloads uploaded assets again to verify uploaded status, size, identity and SHA-256. A matching name alone does not establish success.

Use Python 3.11 and the gh CLI. Prepare tooling with the following commands. Bootstrap downloads the standard bundle at the SHA in `tooling-pin.json` and verifies its digests. It does not write to GitHub.

```text
python bootstrap.py
python mirror.py --verify-tooling
python -m pip install -r .riseon-tooling/tools/riseon/requirements.txt
```

To prepare offline from a local bundle matching the pin, use `python bootstrap.py --source <local-UPM-or-bundle>`. An existing bundle with incorrect bytes causes an error. Anyone changing the pin must prepare and verify a clean bundle separately.

To inspect existing assets, set `GITHUB_REPOSITORY=riseongamestudio/FirebaseMirror`, authenticate gh with suitable read permissions and run `python mirror.py --doctor`. Doctor reads inventory and assets and downloads their bytes again for validation. It does not create, upload or delete assets, or download Google tarballs for missing assets. To inspect new archives, run `python mirror.py --dry-run`. This downloads and validates missing sources without writing to GitHub. Authorized publishers run `python mirror.py` after reviewing the receipt and completing the consumer mapping handoff. Doctor and dry-run also require preflight. Missing or duplicate owners cause failure before any upload.

Publish, doctor and dry-run share the full inventory. The parser checks that the host, path, fragment, stable version and archive label agree. Missing source headings or archive inventory, malformed archive links or a changed GitHub Releases schema cause discovery to fail before asset processing. Check the official sources when investigating these failures. The version count depends on the sources at run time.

Read `mirror-receipt.json` and `mirror-summary.md` for discovered/existing/mirrored/404/rejected/failed counts, provenance URL/ref, terms, manifest license, archive digest and license/notice files. Dry-run also reports validated packages. The producer writes the receipt after each package. Archive failures keep the run failed while valid packages continue to be processed. `unprocessed` counts candidates not processed when the run stopped.

Retain `mirror-verified.json` between runs or select `--checkpoint <path>`. The producer writes it after each successful byte verification. The workflow restores the checkpoint and saves it even when the producer fails. Checkpoints bind the repository, validator fingerprint, provenance, release ID and asset metadata. The producer skips downloading an asset again only when GitHub still reports the same ID, uploaded status, size, URL, update time and verified SHA-256. Assets without an API digest are still downloaded and checked byte for byte. Doctor always downloads the bytes again. For `E_IMMUTABLE`, retain the checkpoint and ask the maintainer to investigate changed or missing assets. An invalid checkpoint schema or mismatched repository/tooling produces `E_CHECKPOINT`. Investigate with a separate checkpoint file.

Retain the full module/version history. The producer fetches the paginated Release list once per run, fetches assets once for each encountered Release and refreshes its cache after creation or upload. When GitHub reports exhausted quota or a secondary rate limit, the producer stops making calls, records reset/retry-after values when supplied by the API and exits 1. Wait until that time, then resume the remaining work with the same checkpoint. Empty or invalid parser output, permission failures and network errors must not be reported as "no new versions". If every candidate returns 404 and no valid assets exist, the producer reports `E_SOURCE_UNAVAILABLE`, exits 1 and creates no empty Release.

Distinguish these failure conditions:

| Status | Operator action |
|---|---|
| HTTP 404 from a Google tarball | Check the module/version in the receipt. Other modules are still processed. |
| 401/403 | Check permissions. Do not treat the Release or tarball as missing. |
| `E_GH_RATE_LIMIT`, GitHub 429 or 403 with rate headers | Check reset/retry-after in the receipt/summary, wait and resume with the same checkpoint. The current run stops at the first rate error. |
| 5xx/transport error or 429 from Google | Check status, stderr and headers. GET attempts are limited to 3 with a maximum retry delay of 10 seconds. Resolve the cause before rerunning. |
| `E_OWNERSHIP` | The registry maintainer checks all 15 modules and their unique owners in consumer main. The producer retains the full historical inventory. |
| `ASSET_PENDING`, starter or size 0 | Record the exact asset ID and ask the maintainer to check whether it has been served before remediation. The producer never deletes or clobbers it. |
| Archive/identity/digest/budget error | Read the diagnostic. Do not upload rejected bytes. |
| Lost upload response | The producer compares observable assets and their bytes. If verification fails, retain the error and rerun to resume missing work. |

Repository maintainers keep served assets immutable. Coordinate with the registry maintainer using the [UPM runbook at the approved revision](https://github.com/riseongamestudio/upm/blob/e5542e61a264342e4cca91761aa0f976b6de8728/docs/troubleshooting.md). Run UPM doctor as described there to download dist and compare served checksums. Index status `COMPLETE` does not prove that an old dist is intact because Index skips served versions. A maintainer may replace a starter only with separate authorization for its exact ID. The mirror cannot automatically repair old assets.

Check `archiveBudget` in the receipt. The producer and Index share the pinned tooling's archive limits: 384 MiB compressed, 1 GiB per file, 1,280 MiB decompressed tar and 20,000 members. The Firebase app 6.16.0 measurement and safety margin are recorded in the UPM configuration. The producer does not override the validator's source/JSON budgets.

## Contributors

Read [CONTRIBUTING](CONTRIBUTING.md) and prepare the verified pinned bundle and its requirements as described above. Then run the offline suite and fixture from the repository root:

```text
python -B -m unittest discover -s tests -v
python -B examples/fixture_adapter.py --receipt fixture-receipt.json --summary fixture-summary.md
```

These checks use fixtures instead of real accounts or assets. The [check workflow](.github/workflows/check.yml) runs them on Windows and Linux and retains fixture diagnostics. They do not establish live publication, indexing or device compatibility.
