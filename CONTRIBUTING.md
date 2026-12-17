<a id="đóng-góp-cho-firebase-mirror"></a>
# Contributing to Firebase Mirror

Before making changes, contributors and reviewers must read the [standard CONTRIBUTING guide](https://github.com/riseongamestudio/upm/blob/5afd0cf00bbfd6c1ec6ceb7006bcffb82373b5a4/CONTRIBUTING.md) and [standards](https://github.com/riseongamestudio/upm/tree/5afd0cf00bbfd6c1ec6ceb7006bcffb82373b5a4/docs/standards) at the SHA recorded in tooling-pin.json. The links above retain their historical revisions. Resolve the current pin for the applicable standards.

When updating `mirror.py`, enumerate all stable versions and modules in MODULES and preserve vendor bytes. When adding a module, compare release notes and packaging scripts from both older and newer SDKs. Keep historical UPM modules in the inventory even after newer SDKs remove them. Tests must use expectations independent of MODULES and cover older/newer version fanout, explicit 404 responses, schema changes and all-404 inventories. Never turn authentication, rate-limit or 5xx failures into not-found results. Provenance must record the URL, version ref and terms. Do not invent commit SHAs for Google tarballs.

Producer changes must retain the G05 Package/Provenance/ReadResult contract and the validator and SemVer implementation at the UPM pin. Use the [offline commands in README](README.md#contributors). Fixtures must prove that doctor/dry-run/validation failures cause no writes, bytes and licenses remain unchanged, partial failures exit 1, resumption never clobbers assets and starters are not counted as complete.

When changing tooling, update the SHA and every file's SHA-256 in tooling-pin.json. Verify before importing or installing requirements and check a clean bundle in a separate test copy. Workflow and Python must read the same pin. Keep Python/JSON/YAML/Markdown files in LF format as specified by .gitattributes. RiseOn's C# BOM/CRLF rules do not apply to vendor tarballs.

Reviewers use the [PR checklist](.github/pull_request_template.md), check that README matches current behavior and require API upgrade guidance in CHANGELOG [Unreleased]. Repository maintainers keep served assets immutable. Registry maintainers own Index/Pages, and organization administrators own secrets. Run offline checks first. Push/tag/release/dispatch operations and changes to real assets require separate operational authorization.
