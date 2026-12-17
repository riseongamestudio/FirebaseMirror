<a id="thay-đổi"></a>
## Changes

Describe the adapter/producer behavior changes and upgrade steps.

<a id="kiểm-trước-khi-merge"></a>
## Pre-merge checks

- [ ] Read CONTRIBUTING/standards at the SHA in tooling-pin.json. Workflow and Python use the same pin.
- [ ] The adapter enumerates every version/module, detects schema changes and distinguishes 404 responses from permission, rate-limit and 5xx errors.
- [ ] The producer preserves vendor bytes/licenses and validates archive/name/version/path/budget before writing.
- [ ] Fixtures cover starters/502 responses, resumption, immutable assets, partial failures across modules, provenance and license receipts.
- [ ] The offline suite and fixtures pass. Reviewers have the commands/logs and explicit unverified limits.
- [ ] README documents roles, scope, optional Index requests and the runbook. CHANGELOG [Unreleased] includes API upgrade guidance.
- [ ] The PR contains no credentials or operations that replace served assets.
