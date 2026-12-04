"""Mirror every discovered Firebase Unity version using the reviewed producer contract."""
import argparse
from dataclasses import asdict, dataclass
import hashlib
from html.parser import HTMLParser
import http.client
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent
ATTEMPTS = 3
HTTP_TIMEOUT = 60
COMMAND_TIMEOUT = 120
MAX_RETRY_DELAY = 10
MAX_DISCOVERED = 20000
SOURCES_URL = "https://raw.githubusercontent.com/riseongamestudio/upm/main/sources.json"



class MirrorError(Exception):
    def __init__(self, code, message, *, status=None, stderr="", headers=None):
        self.code, self.status = code, status
        self.stderr, self.headers = redact(stderr), dict(headers or {})
        super().__init__(redact(message))


def redact(value):
    text = str(value)
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "UPM_INDEX_TOKEN"):
        secret = os.environ.get(name)
        if secret:
            text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"(?i)(authorization[:=]\s*(?:bearer|token)\s+)\S+", r"\1[REDACTED]", text)
    return text[:4000]


def verify_tooling(folder):
    """Hash the pinned first-party module bundle before installing or importing it."""
    pin = json.loads((ROOT / "tooling-pin.json").read_bytes())
    folder = Path(folder).resolve()
    expected_modules = {str(Path(rel).relative_to("tools/riseon"))
                        for rel in pin["files"] if rel.endswith(".py")}
    actual_modules = {path.relative_to(folder / "tools/riseon").as_posix()
                      for path in (folder / "tools/riseon").rglob("*.py")}
    if actual_modules != expected_modules:
        raise MirrorError("E_TOOLING_PIN", "Pinned module inventory differs")
    for rel, expected in pin["files"].items():
        path = folder / rel
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise MirrorError("E_TOOLING_PIN", f"Pinned tooling bytes differ: {rel}")
    return folder


def load_tooling(folder):
    folder = verify_tooling(folder)
    if any(name == "riseon" or name.startswith("riseon.") for name in sys.modules):
        raise MirrorError("E_TOOLING_IMPORT", "Load pinned tooling once, before any riseon import")
    sys.path.insert(0, str(folder / "tools"))
    modules = tuple(importlib.import_module("riseon." + name) for name in ("config", "semver", "validate"))
    for module in modules:
        if not Path(module.__file__).resolve().is_relative_to(folder / "tools/riseon"):
            raise MirrorError("E_TOOLING_IMPORT", "Imported tooling outside the pinned directory")
    return modules


def public_url(value):
    parsed = urllib.parse.urlsplit(value) if isinstance(value, str) else None
    if (not parsed or parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise MirrorError("E_SOURCE_SCHEMA", "Provenance needs a public HTTPS URL without credentials/query/fragment")
    return value


@dataclass(frozen=True)
class Provenance:
    url: str
    license: str
    ref: str | None = None
    sha: str | None = None
    digest: str | None = None


@dataclass(frozen=True)
class ReadResult:
    data: bytes | None
    url: str
    status: int


@dataclass(frozen=True)
class Package:
    name: str
    version: str
    title: str
    notes: str
    read: object
    provenance: Provenance


MODULES = (
    "app", "analytics", "app-check", "auth", "crashlytics", "database", "firebaseai", "firestore", "functions",
    "installations", "messaging", "remote-config", "storage",
    # Retain historical UPM modules even after their removal from new SDK releases.
    "dynamic-links", "instance-id",
)
RELEASE_NOTES = "https://firebase.google.com/support/release-notes/unity"
SDK_REPOSITORY = "firebase/firebase-unity-sdk"
TERMS = "https://firebase.google.com/terms/"
TARBALL = "https://dl.google.com/games/registry/unity/{name}/{name}-{version}.tgz"
MAX_SOURCE_BYTES = 4 * 1024 * 1024
STABLE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")


class _ReleaseNotes(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.current = None
        self.headings = []
        self.link = None
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "h2":
            if self.current is not None:
                raise MirrorError("E_SOURCE_SCHEMA", "Nested release-note headings")
            self.current = []
        if tag == "a" and self.current is None:
            if self.link is not None:
                raise MirrorError("E_SOURCE_SCHEMA", "Nested release-note links")
            self.link = (dict(attrs), [])

    def handle_data(self, data):
        if self.current is not None:
            self.current.append(data)
        if self.link is not None:
            self.link[1].append(data)

    def handle_endtag(self, tag):
        if tag == "h2" and self.current is not None:
            self.headings.append(" ".join("".join(self.current).split()))
            self.current = None
        if tag == "a" and self.link is not None:
            attrs, parts = self.link
            self.links.append((attrs, " ".join("".join(parts).split())))
            self.link = None


def note_versions(data):
    try:
        parser = _ReleaseNotes()
        parser.feed(data.decode("utf-8"))
        parser.close()
        if parser.current is not None or parser.link is not None:
            raise ValueError("Unclosed release-note heading/link")
        found = set()
        for heading in parser.headings:
            if not heading.startswith("Version "):
                continue
            match = re.fullmatch(r"Version (\S+) - .+", heading)
            if not match or not STABLE.fullmatch(match[1]):
                raise ValueError("Invalid Firebase release-note version heading")
            found.add(match[1])
        if not found:
            raise ValueError("Firebase release notes contain no version headings")
        archived = set()
        for attrs, title in parser.links:
            href = attrs.get("href") or ""
            if not (title.startswith("Version ") or ("archive/unity" in href and "#" in href)):
                continue
            target = urllib.parse.urlsplit(urllib.parse.urljoin(RELEASE_NOTES, href))
            match = re.fullmatch(r"Version (\S+) - .+", title)
            if (target.scheme != "https" or target.netloc != "firebase.google.com"
                    or target.path != "/support/release-notes/archive/unity" or target.query
                    or not STABLE.fullmatch(target.fragment) or not match
                    or match[1] != target.fragment
                    or ("id" in attrs and attrs["id"] != target.fragment)):
                raise ValueError("Invalid Firebase archived release-note link")
            archived.add(target.fragment)
        if not archived:
            raise ValueError("Firebase release notes contain no archived version inventory")
        return found | archived
    except (ValueError, UnicodeError) as error:
        raise MirrorError("E_SOURCE_SCHEMA", str(error)) from error


def versions(http, github):
    found = note_versions(http.get(RELEASE_NOTES, limit=MAX_SOURCE_BYTES).data)
    release_count = 0
    for page in range(1, 102):
        rows = github.api(f"repos/{SDK_REPOSITORY}/releases?per_page=100&page={page}")
        if not isinstance(rows, list) or len(rows) > 100:
            raise MirrorError("E_SOURCE_SCHEMA", "Firebase releases must be an array of at most 100 rows")
        for row in rows:
            if (not isinstance(row, dict) or not isinstance(row.get("tag_name"), str)
                    or type(row.get("draft")) is not bool or type(row.get("prerelease")) is not bool):
                raise MirrorError("E_SOURCE_SCHEMA", "Firebase release identity/flags changed schema")
            if row["draft"] or row["prerelease"]:
                continue
            tag = row["tag_name"]
            version = tag[1:] if tag.startswith("v") else tag
            if not STABLE.fullmatch(version):
                raise MirrorError("E_SOURCE_SCHEMA", "Unexpected stable Firebase release tag: " + tag)
            found.add(version)
            release_count += 1
        if len(rows) < 100:
            if not release_count:
                raise MirrorError("E_SOURCE_SCHEMA", "Firebase GitHub releases unexpectedly contain no stable versions")
            return sorted(found, key=lambda value: tuple(map(int, value.split("."))))
    raise MirrorError("E_BUDGET", "Firebase release pagination exceeds budget")


def packages(http=None, github=None, *, archive_limit):
    http = http or Http()
    github = github or GitHub(SDK_REPOSITORY)
    # Discover completely before the producer can create any releases.
    inventory = versions(http, github)
    if (not MODULES or len(set(MODULES)) != len(MODULES)
            or any(not re.fullmatch(r"[a-z][a-z0-9-]*", module) for module in MODULES)):
        raise MirrorError("E_SOURCE_SCHEMA", "Firebase module inventory is invalid")
    for version in inventory:
        for module in MODULES:
            name = "com.google.firebase." + module
            url = TARBALL.format(name=name, version=version)
            yield Package(name, version, f"Firebase {version}",
                "Google's original Firebase Unity UPM archives. Terms: " + TERMS,
                lambda url=url: http.get(url, limit=archive_limit, optional404=True),
                Provenance(url, TERMS, ref=version))



def ownership_preflight(http, repository, inventory, config):
    """Check the consumer's current allowlist before the first release write."""
    try:
        data = http.get(SOURCES_URL, limit=MAX_SOURCE_BYTES).data
        mapping = config.json_object(data)
        if (type(mapping.get("schemaVersion")) is not int or mapping["schemaVersion"] != 1
                or not isinstance(mapping.get("sources"), list)):
            raise ValueError("Invalid consumer sources schema")
        owners, repositories = {}, set()
        for source in mapping["sources"]:
            if not isinstance(source, dict):
                raise ValueError("Invalid source entry")
            repo = source["repository"]
            if not isinstance(repo, str) or repo in repositories:
                raise ValueError("Duplicate/invalid source repository")
            repositories.add(repo)
            if not isinstance(source["packages"], dict) or not source["packages"]:
                raise ValueError("Invalid source packages")
            for name, directory in source["packages"].items():
                if name in owners:
                    raise ValueError("Duplicate package owner: " + name)
                owners[name] = (repo, source["kind"], directory)
        names = {"com.google.firebase." + module for module in MODULES}
        names.update(package.name for package in inventory)
        missing = sorted(name for name in names if owners.get(name) != (repository, "mirror", "."))
        if missing:
            raise ValueError("Missing/wrong mirror owner: " + ", ".join(missing))
        return {"url": SOURCES_URL, "sha256": hashlib.sha256(data).hexdigest(),
                "repository": repository, "modules": len(MODULES)}
    except (ValueError, KeyError, TypeError) as error:
        raise MirrorError("E_OWNERSHIP", str(error)) from error


def stop_github(error):
    return (getattr(error, "code", "") == "E_GH_RATE_LIMIT" or
            (getattr(error, "code", "").startswith("E_GH_") and
             getattr(error, "status", None) in (401, 403, 429)))


class VerifiedCheckpoint:
    """Persist only verified bytes, scoped to repository and validator fingerprint."""
    def __init__(self, path, repository):
        self.path = Path(path)
        pin = json.loads((ROOT / "tooling-pin.json").read_bytes())
        self.scope = {"contract": "riseon-mirror/2", "repository": repository, "tooling": pin}
        self.rows = {}
        if self.path.exists():
            try:
                data = json.loads(self.path.read_bytes())
                if data.get("schemaVersion") != 1 or not isinstance(data.get("verified"), dict):
                    raise ValueError("Invalid checkpoint schema")
                if data.get("scope") != self.scope:
                    raise ValueError("Checkpoint repository/tooling differs; use a separate checkpoint")
                self.rows = data["verified"]
            except (ValueError, AttributeError) as error:
                raise MirrorError("E_CHECKPOINT", str(error)) from error

    def entry(self, package, release, asset):
        key = f"{package.name}@{package.version}"
        identity = {"name": package.name, "version": package.version, "releaseId": release["id"],
                    "provenance": asdict(package.provenance),
                    "asset": {name: asset.get(name) for name in
                              ("id", "name", "state", "size", "digest", "browser_download_url", "updated_at")}}
        previous = self.rows.get(key)
        if key in self.rows:
            if not isinstance(previous, dict) or previous.get("identity") != identity:
                raise MirrorError("E_IMMUTABLE", "Checkpoint asset metadata changed: " + key)
            info = previous.get("result")
            if (not isinstance(info, dict) or not isinstance(info.get("digest"), str)
                    or not re.fullmatch(r"sha256:[0-9a-f]{64}", info["digest"])
                    or info.get("assetId") != asset["id"] or info.get("size") != asset["size"]
                    or info.get("url") != asset["browser_download_url"]
                    or (asset.get("digest") is not None and info["digest"] != asset["digest"])):
                raise MirrorError("E_CHECKPOINT", "Invalid verified result: " + key)
        return key, identity, previous

    def record(self, key, identity, info):
        self.rows[key] = {"identity": identity, "result": info}
        payload = {"schemaVersion": 1, "scope": self.scope, "verified": self.rows}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_bytes((json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        temporary.replace(self.path)


def retry_delay(headers, attempt):
    value = headers.get("retry-after")
    if value is not None:
        try:
            delay = float(value)
        except ValueError:
            return None
        return delay if 0 <= delay <= MAX_RETRY_DELAY else None
    return min(2 ** attempt, MAX_RETRY_DELAY)


def transient(status, headers):
    return status in (429, 500, 502, 503, 504) or (
        status == 403 and (headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers))


class _Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise MirrorError("E_REDIRECT", "Download redirected outside HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Http:
    def __init__(self, *, sleep=time.sleep, opener=None):
        self.sleep = sleep
        self.opener = opener or urllib.request.build_opener(_Redirect()).open

    def get(self, url, *, limit, optional404=False):
        public_url(url)
        for attempt in range(ATTEMPTS):
            try:
                request = urllib.request.Request(url, headers={"User-Agent": "riseon-mirror/1"})
                with self.opener(request, timeout=HTTP_TIMEOUT) as response:
                    status = response.status
                    if status != 200:
                        raise MirrorError("E_HTTP", "Unexpected download status", status=status)
                    length = response.headers.get("Content-Length")
                    if length is not None and (not length.isdigit() or int(length) > limit):
                        raise MirrorError("E_BUDGET", "Download Content-Length exceeds budget or is invalid")
                    data = response.read(limit + 1)
                    if len(data) > limit:
                        raise MirrorError("E_BUDGET", "Download exceeds byte budget")
                    if length is not None and len(data) != int(length):
                        raise MirrorError("E_TRUNCATED", "Download bytes differ from Content-Length")
                    return ReadResult(data, url, 200)
            except urllib.error.HTTPError as error:
                status = error.code
                headers = {key.lower(): value for key, value in error.headers.items()}
                # Preserve a bounded diagnostic, never the request's authorization.
                body = error.read(2048).decode("utf-8", errors="replace")
                error.close()
                if status == 404 and optional404:
                    return ReadResult(None, url, 404)
                delay = retry_delay(headers, attempt)
                if transient(status, headers) and attempt + 1 < ATTEMPTS and delay is not None:
                    self.sleep(delay)
                    continue
                raise MirrorError("E_HTTP", f"GET failed: HTTP {status}", status=status,
                                  stderr=body, headers=headers) from error
            except (urllib.error.URLError, OSError, http.client.IncompleteRead) as error:
                if attempt + 1 < ATTEMPTS:
                    self.sleep(2 ** attempt)
                    continue
                raise MirrorError("E_TRANSPORT", str(error)) from error
        raise AssertionError("unreachable")


class GitHub:
    """GETs retry boundedly. Writes reconcile observed state instead of blind retries."""
    def __init__(self, repository, *, run=subprocess.run, sleep=time.sleep):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository or ""):
            raise MirrorError("E_REPOSITORY", "Set GITHUB_REPOSITORY to owner/repository")
        self.repository, self.run, self.sleep = repository, run, sleep
        self.releases = None
        self.blocked = None

    def command(self, args):
        if self.blocked is not None:
            raise self.blocked
        try:
            return self.run(["gh", *args], capture_output=True, text=True, encoding="utf-8",
                            timeout=COMMAND_TIMEOUT, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            stderr = getattr(error, "stderr", "") or ""
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", errors="replace")
            raise MirrorError("E_GH_TRANSPORT", str(error), stderr=stderr) from error

    def api(self, endpoint, *, absent404=False):
        for attempt in range(ATTEMPTS):
            result = self.command(["api", "--hostname", "github.com", "--include", endpoint])
            # gh --include emits HTTP headers before the JSON, also on HTTP errors.
            match = re.match(r"HTTP/\S+\s+(\d{3})[^\r\n]*\r?\n(.*?)\r?\n\r?\n(.*)\Z",
                             result.stdout, flags=re.S)
            if not match:
                raise MirrorError("E_GH_RESPONSE", "Missing HTTP status/headers from gh api", stderr=result.stderr)
            status = int(match[1])
            headers = {}
            for line in match[2].splitlines():
                key, sep, value = line.partition(":")
                if not sep:
                    raise MirrorError("E_GH_RESPONSE", "Malformed HTTP header", status=status, stderr=result.stderr)
                headers[key.lower()] = value.strip()
            if status in (403, 429) and (headers.get("x-ratelimit-remaining") == "0" or status == 429
                                         or "retry-after" in headers):
                self.blocked = MirrorError("E_GH_RATE_LIMIT",
                    "GitHub quota exhausted; reset=" + headers.get("x-ratelimit-reset", "unknown") +
                    "; retry-after=" + headers.get("retry-after", "unknown") + "; resume from checkpoint",
                    status=status, stderr=result.stderr, headers=headers)
                raise self.blocked
            if headers.get("x-ratelimit-remaining") == "0":
                self.blocked = MirrorError("E_GH_RATE_LIMIT",
                    "GitHub quota exhausted; reset=" + headers.get("x-ratelimit-reset", "unknown") +
                    "; resume from checkpoint", status=403, headers=headers)
            if status == 404 and absent404 and result.returncode != 0:
                return None
            if status == 200 and result.returncode == 0:
                try:
                    return json.loads(match[3])
                except ValueError as error:
                    raise MirrorError("E_GH_SCHEMA", "Invalid JSON response", status=status) from error
            delay = retry_delay(headers, attempt)
            if transient(status, headers) and attempt + 1 < ATTEMPTS and delay is not None:
                self.sleep(delay)
                continue
            raise MirrorError("E_GH_HTTP", f"gh api failed: HTTP {status}, exit {result.returncode}",
                              status=status, stderr=result.stderr, headers=headers)
        raise AssertionError("unreachable")

    def release(self, version, *, refresh=False):
        if self.blocked is not None:
            raise self.blocked
        if self.releases is None:
            releases = {}
            for page in range(1, 102):
                rows = self.api(f"repos/{self.repository}/releases?per_page=100&page={page}")
                if not isinstance(rows, list) or len(rows) > 100:
                    raise MirrorError("E_GH_SCHEMA", "Expected release inventory pages")
                for row in rows:
                    if not isinstance(row, dict) or not isinstance(row.get("tag_name"), str):
                        raise MirrorError("E_GH_SCHEMA", "Invalid release inventory row")
                    tag = row["tag_name"]
                    if tag in releases:
                        raise MirrorError("E_GH_SCHEMA", "Duplicate release tag")
                    releases[tag] = dict(row, assets=None)
                if len(rows) < 100:
                    self.releases = releases
                    break
            else:
                raise MirrorError("E_BUDGET", "Release inventory pagination exceeds budget")
        if refresh:
            endpoint = f"repos/{self.repository}/releases/tags/{urllib.parse.quote(version, safe='')}"
            row = self.api(endpoint, absent404=True)
            self.releases[version] = None if row is None else dict(row, assets=None)
        release = self.releases.get(version)
        if release is None:
            return None
        if (type(release.get("id")) is not int or release["id"] <= 0
                or release.get("tag_name") != version or release.get("draft") is not False):
            raise MirrorError("E_GH_SCHEMA", "Release identity/draft state is invalid")
        if release["assets"] is not None:
            return release
        assets = []
        for page in range(1, 102):
            rows = self.api(f"repos/{self.repository}/releases/{release['id']}/assets?per_page=100&page={page}")
            if not isinstance(rows, list) or len(rows) > 100 or any(not isinstance(row, dict) for row in rows):
                raise MirrorError("E_GH_SCHEMA", "Expected a list of release assets")
            assets.extend(rows)
            if len(rows) < 100:
                release["assets"] = assets
                return release
        raise MirrorError("E_BUDGET", "Release asset pagination exceeds budget")

    def create(self, package):
        return self.write(["release", "create", package.version, "--repo", self.repository,
                           "--title", package.title, "--notes", package.notes])

    def upload(self, version, path):
        return self.write(["release", "upload", version, str(path), "--repo", self.repository])

    def write(self, args):
        result = self.command(args)
        if result.returncode:
            match = re.search(r"HTTP\s+(\d{3})", result.stderr)
            raise MirrorError("E_GH_WRITE", f"gh {args[1]} failed: exit {result.returncode}",
                              status=int(match[1]) if match else None, stderr=result.stderr)


def validate_package(package, semver):
    if not isinstance(package, Package) or not isinstance(package.provenance, Provenance):
        raise MirrorError("E_SOURCE_SCHEMA", "Adapter must yield Package with Provenance")
    try:
        identity = semver.asset_identity(f"{package.name}-{package.version}.tgz")
    except ValueError as error:
        raise MirrorError("E_SOURCE_SCHEMA", str(error)) from error
    if identity != (package.name, package.version) or not callable(package.read):
        raise MirrorError("E_SOURCE_SCHEMA", "Invalid identity/read callback")
    if not all(isinstance(x, str) and x.strip() and len(x) <= 100000 for x in (package.title, package.notes)):
        raise MirrorError("E_SOURCE_SCHEMA", "Release title and notes must be nonempty strings")
    p = package.provenance
    public_url(p.url)
    if not isinstance(p.license, str) or not p.license.strip():
        raise MirrorError("E_SOURCE_SCHEMA", "Adapter must state the upstream license or terms URL")
    if p.ref is not None and (not isinstance(p.ref, str) or not p.ref):
        raise MirrorError("E_SOURCE_SCHEMA", "Source ref must be nonempty when present")
    if p.sha is not None and not re.fullmatch(r"[0-9a-f]{40}", p.sha):
        raise MirrorError("E_SOURCE_SCHEMA", "Source SHA must be a resolved full commit SHA")
    if p.digest is not None and not re.fullmatch(r"sha256:[0-9a-f]{64}", p.digest):
        raise MirrorError("E_SOURCE_SCHEMA", "Source digest must be sha256:<hex> of the returned archive")


class Producer:
    def __init__(self, tooling, github, http, *, checkpoint=None):
        self.config, self.semver, self.validator = tooling
        self.github, self.http = github, http
        self.mode = "publish"
        self.checkpoint = checkpoint

    def archive(self, data, package):
        if not isinstance(data, bytes) or not data or len(data) > self.config.MAX_ARCHIVE_BYTES:
            raise MirrorError("E_ARCHIVE", "Expected nonempty archive bytes within compressed budget")
        try:
            with tempfile.TemporaryDirectory(prefix="riseon-mirror-") as temp:
                path = Path(temp) / "package.tgz"
                path.write_bytes(data)
                files = self.validator.read_archive(path)
            manifest = self.config.json_object(files["package.json"])
            self.semver.parse(manifest.get("version"))
            if not self.validator.valid_dependencies(manifest.get("dependencies", {})):
                raise ValueError("Dependency versions must be exact UPM versions")
            if (manifest.get("name"), manifest.get("version")) != (package.name, package.version):
                raise ValueError("Manifest identity differs from discovered name/version")
        except (ValueError, UnicodeError, EOFError, OSError, tarfile.TarError) as error:
            raise MirrorError("E_ARCHIVE", str(error)) from error
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        if package.provenance.digest is not None and digest != package.provenance.digest:
            raise MirrorError("E_DIGEST", "Archive differs from the adapter's expected digest")
        licenses = {name: hashlib.sha256(content).hexdigest() for name, content in files.items()
                    if Path(name).name.lower().startswith(("license", "licence", "notice", "copying"))}
        return {"digest": digest, "size": len(data), "license": manifest.get("license"), "licenseFiles": licenses}

    def present(self, release, package, *, expected_digest=None):
        known = self.checkpoint is not None and f"{package.name}@{package.version}" in self.checkpoint.rows
        if release is None:
            if known:
                raise MirrorError("E_IMMUTABLE", "Checkpoint release is missing")
            return None
        filename = f"{package.name}-{package.version}.tgz"
        matches = [row for row in release["assets"] if row.get("name") == filename]
        if len(matches) > 1:
            raise MirrorError("E_GH_SCHEMA", "Duplicate asset name")
        if not matches:
            if known:
                raise MirrorError("E_IMMUTABLE", "Checkpoint asset is missing")
            return None
        asset = matches[0]
        size = asset.get("size")
        if asset.get("state") != "uploaded" or type(size) is not int or size <= 0:
            raise MirrorError("ASSET_PENDING", f"Asset ID {asset.get('id')} is incomplete; maintainer must inspect before remediation")
        if size > self.config.MAX_ARCHIVE_BYTES:
            raise MirrorError("E_BUDGET", "Existing asset exceeds compressed budget")
        if type(asset.get("id")) is not int or asset["id"] <= 0:
            raise MirrorError("E_GH_SCHEMA", "Missing asset ID")
        url = asset.get("browser_download_url")
        expected = f"https://github.com/{self.github.repository}/releases/download/{package.version}/{filename}"
        if url != expected:
            raise MirrorError("E_GH_SCHEMA", "Asset download URL differs from repository/tag/name")
        previous = None
        if self.checkpoint is not None:
            key, identity, previous = self.checkpoint.entry(package, release, asset)
            if previous is not None and asset.get("digest") is not None and self.mode != "doctor":
                if expected_digest is not None and previous["result"]["digest"] != expected_digest:
                    raise MirrorError("E_IMMUTABLE", "Observed asset differs from validated upload")
                return dict(previous["result"], checkpointVerified=True)
        data = self.http.get(url, limit=self.config.MAX_ARCHIVE_BYTES).data
        if len(data) != size:
            raise MirrorError("E_TRUNCATED", "Existing asset size differs from downloaded bytes")
        info = self.archive(data, package)
        if asset.get("digest") is not None and asset["digest"] != info["digest"]:
            raise MirrorError("E_DIGEST", "GitHub digest differs from downloaded asset")
        if expected_digest is not None and info["digest"] != expected_digest:
            raise MirrorError("E_IMMUTABLE", "Observed asset differs from validated upload")
        info = dict(info, assetId=asset["id"], url=url)
        if previous is not None and previous["result"]["digest"] != info["digest"]:
            raise MirrorError("E_IMMUTABLE", "Checkpoint digest differs from downloaded bytes")
        if self.checkpoint is not None:
            self.checkpoint.record(key, identity, info)
        return info

    def publish(self, package):
        validate_package(package, self.semver)
        release = self.github.release(package.version)
        present = self.present(release, package)
        if present:
            return "existing", present
        if self.mode == "doctor":
            raise MirrorError("ASSET_MISSING", "No asset for this discovered package/version; rerun publisher to resume")
        result = package.read()
        if not isinstance(result, ReadResult) or result.url != package.provenance.url:
            raise MirrorError("E_SOURCE_SCHEMA", "read() must return ReadResult for the declared source URL")
        if result.data is None:
            if result.status != 404:
                raise MirrorError("E_SOURCE_SCHEMA", "None requires a confirmed source HTTP 404")
            return "404", {"status": 404, "url": result.url}
        if result.status != 200:
            raise MirrorError("E_SOURCE_SCHEMA", "Archive bytes require source status 200")
        info = self.archive(result.data, package)
        if self.mode == "dry-run":
            return "validated", info
        create_failure = None
        if release is None:
            failure = None
            try:
                self.github.create(package)
            except MirrorError as error:
                if stop_github(error):
                    raise
                failure = error
            create_failure = failure
            try:
                release = self.github.release(package.version, refresh=True)
                present = self.present(release, package, expected_digest=info["digest"])
            except MirrorError as error:
                if failure:
                    error.write_error = error_info(failure)
                raise
            if release is None:
                raise failure or MirrorError("E_GH_WRITE", "Created release is not observable; rerun to resume")
            if present:
                if present["digest"] != info["digest"]:
                    raise MirrorError("E_IMMUTABLE", "Concurrent asset differs from validated bytes")
                if failure:
                    present["reconciledWriteError"] = error_info(failure)
                return "existing", present
        with tempfile.TemporaryDirectory(prefix="riseon-mirror-upload-") as temp:
            path = Path(temp) / f"{package.name}-{package.version}.tgz"
            path.write_bytes(result.data)
            failure = None
            try:
                self.github.upload(package.version, path)
            except MirrorError as error:
                if stop_github(error):
                    raise
                failure = error
            try:
                present = self.present(self.github.release(package.version, refresh=True), package, expected_digest=info["digest"])
            except MirrorError as error:
                if failure:
                    error.write_error = error_info(failure)
                raise
            if not present:
                raise failure or MirrorError("E_UPLOAD_UNVERIFIED", "Uploaded asset is not observable; rerun to resume")
            if present["digest"] != info["digest"]:
                raise MirrorError("E_IMMUTABLE", "Uploaded asset differs from validated bytes")
        if failure:
            present["reconciledWriteError"] = error_info(failure)
        if create_failure:
            present["reconciledCreateError"] = error_info(create_failure)
        return "mirrored", present


def error_info(error):
    result = {"code": getattr(error, "code", "E_UNEXPECTED"), "message": redact(error),
            "status": getattr(error, "status", None), "stderr": getattr(error, "stderr", ""),
            "headers": {key: value for key, value in getattr(error, "headers", {}).items()
                        if key in ("retry-after", "x-ratelimit-remaining", "x-ratelimit-reset", "x-github-request-id")}}
    if hasattr(error, "write_error"):
        result["writeError"] = error.write_error
    return result


def run(packages, producer, receipt_path, summary_path, *, require_available=False, preflight=None):
    receipt = {"schemaVersion": 1, "contract": "riseon-mirror/1",
        "archiveBudget": {key: getattr(producer.config, key) for key in ("MAX_ARCHIVE_BYTES", "MAX_ARCHIVE_FILE_BYTES", "MAX_ARCHIVE_TOTAL_BYTES", "MAX_FILES")}, "toolingSha": json.loads(
        (ROOT / "tooling-pin.json").read_bytes())["sha"], "indexRequest": "INDEX_NOT_REQUESTED", "mode": producer.mode, "partial": False,
        "summary": {key: 0 for key in ("discovered", "existing", "mirrored", "404", "rejected", "failed")},
        "packages": [], "errors": [], "unprocessed": 0}
    if producer.mode == "dry-run":
        receipt["summary"]["validated"] = 0
    seen = set()
    try:
        # Discover fully before any writes: a broken parser must not produce a partial inventory silently.
        inventory = []
        for package in packages():
            if len(inventory) >= MAX_DISCOVERED:
                raise MirrorError("E_BUDGET", "Discovery count exceeds budget")
            inventory.append(package)
        if not inventory:
            raise MirrorError("E_SOURCE_SCHEMA", "Source unexpectedly yielded no packages")
        receipt["summary"]["discovered"] = len(inventory)
        receipt["unprocessed"] = len(inventory)
        for package in inventory:
            validate_package(package, producer.semver)
            identity = package.name, package.version
            if identity in seen:
                raise MirrorError("E_SOURCE_SCHEMA", "Duplicate discovered package/version")
            seen.add(identity)
        if preflight is not None:
            receipt["ownership"] = preflight(inventory)
        for package in inventory:
            row = {"name": package.name, "version": package.version, "provenance": asdict(package.provenance)}
            halt = False
            try:
                state, result = producer.publish(package)
                row.update(state=state, result=result)
            except Exception as error:
                halt = stop_github(error)
                code = getattr(error, "code", "E_UNEXPECTED")
                state = "rejected" if code in ("E_ARCHIVE", "E_DIGEST", "E_SOURCE_SCHEMA", "E_BUDGET", "E_IMMUTABLE") else "failed"
                row.update(state=state, error=error_info(error))
                print(json.dumps(dict(package=package.name, version=package.version, **error_info(error))), file=sys.stderr)
            receipt["summary"][row["state"]] += 1
            receipt["packages"].append(row)
            receipt["unprocessed"] = len(inventory) - len(receipt["packages"])
            receipt["partial"] = bool(receipt["summary"]["failed"] or receipt["summary"]["rejected"])
            save(receipt, receipt_path, summary_path)
            if halt:
                break
    except Exception as error:
        receipt["errors"].append(error_info(error))
        print(json.dumps(error_info(error)), file=sys.stderr)
        receipt["summary"]["failed"] += 1
    if (require_available and receipt["summary"]["404"]
            and not (receipt["summary"]["failed"] or receipt["summary"]["rejected"])
            and not any(receipt["summary"].get(key, 0) for key in ("existing", "mirrored", "validated"))):
        error = MirrorError("E_SOURCE_UNAVAILABLE", "Every upstream candidate returned 404; inspect source URLs and inventory")
        receipt["errors"].append(error_info(error))
        receipt["summary"]["failed"] += 1
        print(json.dumps(error_info(error)), file=sys.stderr)
    receipt["partial"] = bool(receipt["summary"]["failed"] or receipt["summary"]["rejected"])
    save(receipt, receipt_path, summary_path)
    return 1 if receipt["partial"] else 0


def save(receipt, receipt_path, summary_path):
    receipt_path = Path(receipt_path)
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    temporary = receipt_path.with_name(receipt_path.name + ".tmp")
    temporary.write_bytes(payload)
    temporary.replace(receipt_path)
    lines = ["# Mirror", "", "| State | Count |", "|---|---:|"]
    lines += [f"| {key} | {value} |" for key, value in receipt["summary"].items()]
    lines += ["", "Unprocessed: " + str(receipt.get("unprocessed", 0))]
    lines += ["", "Index request: " + receipt["indexRequest"], "", "See the receipt artifact for per-package diagnostics."]
    lines += ["", "| Package | Version | State | Diagnostic |", "|---|---|---|---|"]
    for row in receipt["packages"]:
        diagnostic = row.get("error", {}).get("code", "")
        if row.get("error"):
            diagnostic += ": " + row["error"]["message"].replace("|", "/").replace("\n", " ")
        lines.append(f"| {row['name']} | {row['version']} | {row['state']} | {diagnostic} |")
    for error in receipt["errors"]:
        lines.append("\nError: " + error["code"])
    summary_path = Path(summary_path)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tooling-dir", default=str(ROOT / ".riseon-tooling"))
    parser.add_argument("--receipt", default="mirror-receipt.json")
    parser.add_argument("--summary", default="mirror-summary.md")
    parser.add_argument("--checkpoint", default="mirror-verified.json", help="Persist verified immutable assets for resume")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify-tooling", action="store_true", help="Check bundle bytes without importing third-party dependencies")
    mode.add_argument("--doctor", action="store_true", help="Inspect assets without any writes")
    mode.add_argument("--dry-run", action="store_true", help="Validate missing upstream archives without any writes")
    mode.add_argument("--record-index", choices=("INDEX_NOT_REQUESTED", "INDEX_REQUESTED", "INDEX_REQUEST_FAILED"))
    args = parser.parse_args()
    if args.record_index:
        try:
            receipt = json.loads(Path(args.receipt).read_bytes())
            receipt["indexRequest"] = args.record_index
            save(receipt, args.receipt, args.summary)
            return 0
        except Exception as error:
            print(json.dumps(error_info(error)), file=sys.stderr)
            return 1
    try:
        if args.verify_tooling:
            verify_tooling(args.tooling_dir)
            print("Pinned tooling bytes verified")
            return 0
        tooling = load_tooling(args.tooling_dir)
        github = GitHub(os.environ.get("GITHUB_REPOSITORY"))
        http = Http()
        checkpoint = VerifiedCheckpoint(args.checkpoint, github.repository)
        producer = Producer(tooling, github, http, checkpoint=checkpoint)
        producer.mode = "doctor" if args.doctor else "dry-run" if args.dry_run else "publish"
        return run(lambda: packages(archive_limit=tooling[0].MAX_ARCHIVE_BYTES), producer, args.receipt, args.summary, require_available=True,
                   preflight=lambda inventory: ownership_preflight(http, github.repository, inventory, tooling[0]))
    except Exception as error:
        receipt = {"schemaVersion": 1, "partial": True, "indexRequest": "INDEX_NOT_REQUESTED",
                   "summary": {"discovered": 0, "existing": 0, "mirrored": 0, "404": 0, "rejected": 0, "failed": 1},
                   "packages": [], "errors": [error_info(error)]}
        save(receipt, args.receipt, args.summary)
        print(json.dumps(error_info(error)), file=sys.stderr)
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(redact(error), file=sys.stderr)
        sys.exit(1)
