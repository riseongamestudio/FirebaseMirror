"""Mirrors Google's Firebase packages for Unity into this repo's releases, for the RiseOn UPM registry.

Every package of every Firebase version Google still serves a UPM tarball for is taken from that tarball, byte for byte.
The versions are those Firebase's Unity release notes and its SDK's GitHub releases name; a version or a package Google
serves no tarball for is passed over. Each version gets a release named after it, holding one
"<package name>-<version>.tgz" per package; an asset already there is never uploaded again.

    python mirror.py      # needs GH_TOKEN and GITHUB_REPOSITORY, as the workflow sets them
"""
import json, os, re, subprocess, tempfile, urllib.error, urllib.request

PACKAGES = [
    "app", "analytics", "app-check", "auth", "crashlytics", "database", "firebaseai", "firestore", "functions",
    "installations", "messaging", "remote-config", "storage",
]
RELEASE_NOTES = "https://firebase.google.com/support/release-notes/unity"
TARBALL = "https://dl.google.com/games/registry/unity/com.google.firebase.{0}/com.google.firebase.{0}-{1}.tgz"


def fetch(url, api=False):
    headers = {"User-Agent": "riseon-firebase-mirror"}
    if api:
        headers["Authorization"] = "Bearer " + os.environ["GH_TOKEN"]
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=600) as response:
        return response.read()


def gh(*args, check=True):
    return subprocess.run(["gh", *args, "-R", os.environ["GITHUB_REPOSITORY"]], check=check, capture_output=True, text=True)


def versions():
    # The release notes go back to 1.0.0; the SDK's GitHub releases start at 8.x but may name a version first.
    found = set(re.findall(r"Version (\d+\.\d+\.\d+)", fetch(RELEASE_NOTES).decode("utf-8", "replace")))
    page = 1
    while True:
        url = f"https://api.github.com/repos/firebase/firebase-unity-sdk/releases?per_page=100&page={page}"
        releases = json.loads(fetch(url, api=True))
        if not releases:
            return sorted(found, key=lambda each: tuple(map(int, each.split("."))))
        for release in releases:
            version = release["tag_name"].lstrip("v")
            if release["draft"] or release["prerelease"] or not re.fullmatch(r"\d+\.\d+\.\d+", version):
                continue
            found.add(version)
        page += 1


def main():
    for version in versions():
        view = gh("release", "view", version, "--json", "assets", check=False)
        present = {each["name"] for each in json.loads(view.stdout)["assets"]} if view.returncode == 0 else set()
        for package in PACKAGES:
            asset = f"com.google.firebase.{package}-{version}.tgz"
            if asset in present:
                continue
            try:
                data = fetch(TARBALL.format(package, version))
            except urllib.error.HTTPError as error:
                if error.code != 404:
                    raise
                print(f"{asset}: Google publishes no tarball for it")
                continue
            with tempfile.TemporaryDirectory() as temp:
                path = os.path.join(temp, asset)
                with open(path, "wb") as file:
                    file.write(data)
                if view.returncode != 0:
                    gh("release", "create", version, path, "--title", f"Firebase {version}",
                       "--notes", "Google's Firebase packages for Unity, as Google publishes them.")
                    view = gh("release", "view", version, "--json", "assets")
                else:
                    # A run that failed after this upload left the file half there; the next run puts it up again.
                    gh("release", "upload", version, path, "--clobber")
            print("mirrored", asset, flush=True)


if __name__ == "__main__":
    main()