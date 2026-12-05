#!/usr/bin/env python3
"""Point the Armbian entries in customList/ at the newest Rock 5 ITX builds.

Run it by hand from anywhere in the repository:

    python3 tools/update_images.py --dry-run    # report only, change nothing
    python3 tools/update_images.py              # update the entry files
    python3 tools/update_images.py --upload     # also copy new images to a GitHub release

Roobi needs the exact size and md5 of every downloaded file, and the unpacked
size of the image. Armbian publishes only a sha256, so for each new build this
script downloads the image once, checks it against Armbian's sha256, and
writes size, md5, unpacked size, URL, version and date into the entry.

Rules it keeps:
- One URL per download item. Roobi joins several URLs as chunks of one file,
  so a second "mirror" URL breaks the md5 check.
- Radxa's signed helper files (tools/radxa_helpers.json) are copied as they are.
  The script stops if a local copy is not byte-identical.
- The image URL is this repo's GitHub release copy when it exists, otherwise
  Armbian's archive URL. Armbian's archive keeps only the newest build, so
  use --upload (needs the gh CLI) to keep an entry installable after the next
  Armbian release.

Standard library only. Python 3.8 or later.
"""
from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import hashlib
import json
import lzma
import posixpath
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Callable, Dict, List, Optional, Tuple

REPO = "nyecov/roobi-config-anyOS"
BOARD = "rock-5-itx"
ARMBIAN = "https://dl.armbian.com"
USER_AGENT = "roobi-config-anyOS-update-images/1"
ROOT = Path(__file__).resolve().parent.parent
CHUNK = 1 << 20

DISTROS = {
    "bookworm": "Debian 12 Bookworm",
    "trixie": "Debian 13 Trixie",
    "forky": "Debian 14 Forky",
    "noble": "Ubuntu 24.04 Noble",
    "resolute": "Ubuntu 26.04 Resolute",
}
OMV_FOR_DISTRO = {"bookworm": "7", "trixie": "8"}

ARMBIAN_FILE = re.compile(
    r"^Armbian_(?P<version>\d[^_]*)_(?P<board>[^_]+)_(?P<distro>[a-z]+)_"
    r"(?P<branch>[a-z]+)_(?P<kernel>\d[^_]*)_(?P<variant>.+)\.img\.xz$"
)


@dataclass(frozen=True)
class Target:
    """One catalog entry that follows an Armbian download link."""

    key: str
    entry: str  # file name under customList/
    uuid: str
    name: str  # str.format() template, fields from ArmbianImage.fields()
    links: Tuple[str, ...]  # Armbian redirect names under dl.armbian.com/<board>/, tried in order
    note: str = ""
    extra_files: Tuple[str, ...] = ()  # repo files (relative to customList/assets/) added to the download list
    optional: bool = False  # True: no entry until Armbian publishes such an image


TARGETS = (
    Target(
        key="trixie",
        entry="Armbian_Rock-5-itx_Trixie.json",
        uuid="c1fcf90fc85a450e85d1ae35628dece5",
        name="Armbian Debian 13 Trixie minimal",
        links=("Trixie_vendor_minimal",),
        note="To add OpenMediaVault 8, pick the 'Trixie + OMV 8' entry instead, or follow the omv-extras guide after first boot.",
    ),
    Target(
        key="resolute",
        entry="Armbian_Rock-5-itx_Resolute.json",
        uuid="c1fcf90fc85a450e85d1ae35628dece6",
        name="Armbian Ubuntu 26.04 minimal",
        links=("Resolute_vendor_minimal",),
    ),
    Target(
        key="trixie-omv8",
        entry="Armbian_Rock-5-itx_Trixie_OMV8.json",
        uuid="c1fcf90fc85a450e85d1ae35628dece7",
        name="Armbian Trixie + OMV 8 (installs on first boot)",
        links=("Trixie_vendor_minimal",),
        note=(
            "after.sh queues the omv-extras OpenMediaVault 8 installer for the first boot. "
            "Needs wired internet. Takes up to 30 minutes and reboots twice; "
            "progress is in /var/log/roobi-omv8-install.log. Web UI login: admin / openmediavault."
        ),
        extra_files=("omv8/after.sh",),
    ),
    Target(
        key="omv",
        entry="Armbian_Rock-5-itx_OMV.json",
        uuid="c1fcf90fc85a450e85d1ae35628dece8",
        name="Armbian OMV {omv} preinstalled ({distro_name})",
        links=("Trixie_vendor_minimal-omv", "Bookworm_vendor_minimal-omv"),
        note="OpenMediaVault comes preinstalled. Web UI login: admin / openmediavault.",
        optional=True,
    ),
)


class UpdateError(Exception):
    """A problem the user has to look at. The entry stays as it was."""


# ---------------------------------------------------------------- parsing


@dataclass(frozen=True)
class ArmbianImage:
    file_name: str
    version: str
    distro: str
    branch: str
    kernel: str
    variant: str
    sha256: str
    url: str  # Armbian's versioned archive URL (a redirect to a mirror)

    def fields(self) -> Dict[str, str]:
        return {
            "version": self.version,
            "distro": self.distro,
            "distro_name": DISTROS.get(self.distro, self.distro.title()),
            "branch": self.branch,
            "kernel": self.kernel,
            "variant": self.variant,
            "omv": OMV_FOR_DISTRO.get(self.distro, "?"),
        }


def parse_armbian_name(file_name: str) -> Optional[Dict[str, str]]:
    """Split an Armbian image file name into its parts, or None if it is not one."""
    match = ARMBIAN_FILE.match(file_name)
    return match.groupdict() if match else None


def parse_sha_file(text: str) -> Tuple[str, Optional[str]]:
    """Read Armbian's .sha file: '<sha256> <file name>' (sha256sum format)."""
    parts = text.split()
    if not parts or not re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
        raise UpdateError(f"not a sha256 file: {text[:80]!r}")
    name = parts[1].lstrip("*") if len(parts) > 1 else None
    return parts[0].lower(), name


def version_key(version: str) -> Tuple[int, ...]:
    """'26.11.3' -> (26, 11, 3); '26.2.0-trunk.103' -> (26, 2, 0, 103)."""
    return tuple(int(n) for n in re.findall(r"\d+", version))


# ---------------------------------------------------------------- measuring


class XzSizeCounter:
    """Counts the unpacked bytes of .xz data fed to it, without keeping them.

    Decompressing also checks the data: a corrupt or cut-off file raises.
    Handles several concatenated streams and stream padding.
    """

    def __init__(self) -> None:
        self.total = 0
        self.streams = 0
        self._dec: Optional[lzma.LZMADecompressor] = None

    def feed(self, data: bytes) -> None:
        while data:
            if self._dec is None:
                data = data.lstrip(b"\0")  # stream padding between streams
                if not data:
                    return
                self._dec = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
            try:
                self.total += len(self._dec.decompress(data, max_length=CHUNK))
                while not self._dec.eof and not self._dec.needs_input:
                    self.total += len(self._dec.decompress(b"", max_length=CHUNK))
            except lzma.LZMAError as err:
                raise UpdateError(f"the .xz data is corrupt: {err}") from err
            if self._dec.eof:
                data = self._dec.unused_data
                self._dec = None
                self.streams += 1
            else:
                data = b""

    def finish(self) -> int:
        if self._dec is not None or self.streams == 0:
            raise UpdateError("the .xz data is cut off")
        return self.total


@dataclass(frozen=True)
class FileFacts:
    size: int
    md5: str
    sha256: str
    unpacked_size: int


def measure(
    stream: BinaryIO,
    sink: Optional[BinaryIO] = None,
    progress: Optional[Callable[[int], None]] = None,
) -> FileFacts:
    """Read an .img.xz stream once: size, md5, sha256 and unpacked size."""
    md5, sha256, xz = hashlib.md5(), hashlib.sha256(), XzSizeCounter()
    size = 0
    while True:
        block = stream.read(CHUNK)
        if not block:
            break
        size += len(block)
        md5.update(block)
        sha256.update(block)
        xz.feed(block)
        if sink is not None:
            sink.write(block)
        if progress is not None:
            progress(size)
    return FileFacts(size, md5.hexdigest(), sha256.hexdigest(), xz.finish())


def file_md5(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


# ---------------------------------------------------------------- network


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


class Http:
    """The few HTTP calls the updater makes. Tests replace it with a fake."""

    def __init__(self, timeout: float = 60) -> None:
        self.timeout = timeout
        self._plain = urllib.request.build_opener(_NoRedirect)

    def _request(self, url: str, method: str = "GET") -> urllib.request.Request:
        return urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT})

    def redirect_target(self, url: str) -> Optional[str]:
        """Where url redirects to, or None if it answers without a redirect."""
        try:
            with self._plain.open(self._request(url, "HEAD"), timeout=self.timeout):
                return None
        except urllib.error.HTTPError as err:
            if 300 <= err.code < 400 and err.headers.get("Location"):
                return urllib.parse.urljoin(url, err.headers["Location"])
            if err.code == 404:
                return None
            raise UpdateError(f"HEAD {url}: HTTP {err.code}") from err
        except urllib.error.URLError as err:
            raise UpdateError(f"HEAD {url}: {err.reason}") from err

    def get_text(self, url: str) -> str:
        try:
            with urllib.request.urlopen(self._request(url), timeout=self.timeout) as resp:
                return resp.read(1 << 16).decode("utf-8", "replace")
        except urllib.error.HTTPError as err:
            raise UpdateError(f"GET {url}: HTTP {err.code}") from err
        except urllib.error.URLError as err:
            raise UpdateError(f"GET {url}: {err.reason}") from err

    def open(self, url: str):
        """Open url for streaming. The result has .read(), .headers and works with `with`."""
        try:
            return urllib.request.urlopen(self._request(url), timeout=self.timeout)
        except urllib.error.HTTPError as err:
            raise UpdateError(f"GET {url}: HTTP {err.code}") from err
        except urllib.error.URLError as err:
            raise UpdateError(f"GET {url}: {err.reason}") from err


def resolve(http: Http, link: str) -> Optional[ArmbianImage]:
    """Follow one Armbian download link to the build it points at.

    dl.armbian.com/<board>/<link> redirects to .../archive/<image file> while
    the build exists. For a name it does not know, it redirects to the same
    path on a mirror instead, so anything that is not an Armbian file name
    means "not published".
    """
    link_url = f"{ARMBIAN}/{BOARD}/{link}"
    location = http.redirect_target(link_url)
    if not location:
        return None
    file_name = posixpath.basename(urllib.parse.urlparse(location).path)
    parts = parse_armbian_name(file_name)
    if parts is None:
        return None
    sha256, sha_name = parse_sha_file(http.get_text(link_url + ".sha"))
    if sha_name and sha_name != file_name:
        raise UpdateError(
            f"{link}: the .sha file is for {sha_name} but the image is {file_name}. "
            "Armbian is probably mid-release; try again later."
        )
    return ArmbianImage(
        file_name=file_name,
        version=parts["version"],
        distro=parts["distro"],
        branch=parts["branch"],
        kernel=parts["kernel"],
        variant=parts["variant"],
        sha256=sha256,
        url=f"{ARMBIAN}/{BOARD}/archive/{file_name}",
    )


def mirror_url(repo: str, image: ArmbianImage) -> str:
    return f"https://github.com/{repo}/releases/download/{release_tag(image)}/{image.file_name}"


def release_tag(image: ArmbianImage) -> str:
    return f"armbian-{image.version}"


def upload_to_release(repo: str, image: ArmbianImage, path: Path) -> None:
    """Copy the image to this repo's GitHub release armbian-<version> with the gh CLI."""
    if shutil.which("gh") is None:
        raise UpdateError("--upload needs the GitHub CLI (gh), signed in to an account that can write to " + repo)
    tag = release_tag(image)
    exists = subprocess.run(["gh", "release", "view", tag, "--repo", repo], capture_output=True).returncode == 0
    if not exists:
        notes = (
            f"Copies of Armbian {image.version} images for the Radxa Rock 5 ITX, so the Roobi entries keep "
            "working after Armbian's archive moves on. Checked against Armbian's sha256. "
            "Made by tools/update_images.py."
        )
        subprocess.run(
            ["gh", "release", "create", tag, "--repo", repo, "--title", f"Armbian {image.version} images", "--notes", notes],
            check=True,
        )
    subprocess.run(["gh", "release", "upload", tag, str(path), "--repo", repo, "--clobber"], check=True)


# ---------------------------------------------------------------- the catalog


def load_json(path: Path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def dump_json(data) -> str:
    return json.dumps(data, indent=4, ensure_ascii=False) + "\n"


def write_json(path: Path, data) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(dump_json(data))


def raw_url(repo: str, path: str) -> str:
    return f"https://raw.githubusercontent.com/{repo}/main/{path}"


def helper_items(root: Path, repo: str) -> List[dict]:
    """Radxa's helper download items, after checking the local copies byte for byte."""
    items = []
    for helper in load_json(root / "tools" / "radxa_helpers.json")["helpers"]:
        path = root / helper["path"]
        if not path.is_file():
            raise UpdateError(f"{helper['path']} is missing")
        size, md5 = path.stat().st_size, file_md5(path)
        if (size, md5) != (helper["size"], helper["md5"]):
            raise UpdateError(
                f"{helper['path']} is not Radxa's original (size {size}, md5 {md5}; "
                f"expected {helper['size']}, {helper['md5']}). Restore it from git or from "
                f"{helper['radxa_url']}, and keep .gitattributes so git does not change line endings."
            )
        items.append(
            {
                "file_name": helper["file_name"],
                "size": helper["size"],
                "urls": [raw_url(repo, helper["path"])],
                "md5": helper["md5"],
                "sig": helper["sig"],
            }
        )
    return items


def extra_items(root: Path, repo: str, target: Target) -> List[dict]:
    items = []
    for rel in target.extra_files:
        path = root / "customList" / "assets" / rel
        if not path.is_file():
            raise UpdateError(f"customList/assets/{rel} is missing")
        items.append(
            {
                "file_name": posixpath.basename(rel),
                "size": path.stat().st_size,
                "urls": [raw_url(repo, f"customList/assets/{rel}")],
                "md5": file_md5(path),
            }
        )
    return items


def is_image(item: dict) -> bool:
    return item.get("file_name", "").endswith((".img", ".img.gz", ".img.xz"))


def current_image(entry: Optional[dict]) -> Optional[dict]:
    if not entry:
        return None
    download = entry.get("download", [])
    if isinstance(download, dict):
        download = [download]
    return next((item for item in download if is_image(item)), None)


def build_entry(
    target: Target,
    image: ArmbianImage,
    facts: FileFacts,
    url: str,
    date: str,
    helpers: List[dict],
    extras: List[dict],
    repo: str,
) -> dict:
    fields = image.fields()
    description = (
        f"Armbian {image.version}, {fields['distro_name']}, {image.branch} kernel {image.kernel}, "
        f"{image.variant} image. {target.note}"
    ).strip()
    return {
        "script_version": "1",
        "uuid": target.uuid,
        "name": target.name.format(**fields),
        "description": {"en": description},
        "img": raw_url(repo, "customList/assets/pic/armbian.svg"),
        "version": image.version,
        "author": "Armbian",
        "date": date,
        "download": helpers
        + extras
        + [{"file_name": image.file_name, "size": facts.size, "urls": [url], "md5": facts.md5}],
        "scripts": [{"type": "auto", "text": "start", "size": facts.unpacked_size}],
    }


def update_list(list_data: List[dict], target: Target, name: str, repo: str) -> List[dict]:
    """Add or rename target's row in list.json. Rows keep their order; new rows
    go after the last row this script manages."""
    row = {"uuid": target.uuid, "name": name, "url": raw_url(repo, f"customList/{target.entry}")}
    result = [dict(r) for r in list_data]
    for i, existing in enumerate(result):
        if existing.get("uuid") == target.uuid:
            result[i] = row
            return result
    managed = {t.uuid for t in TARGETS}
    last = max((i for i, r in enumerate(result) if r.get("uuid") in managed), default=-1)
    result.insert(last + 1, row)
    return result


# ---------------------------------------------------------------- the run


@dataclass
class Options:
    dry_run: bool = False
    force: bool = False
    upload: bool = False
    download_dir: Optional[Path] = None
    only: Tuple[str, ...] = ()
    repo: str = REPO


@dataclass
class Downloaded:
    facts: FileFacts
    date: str
    path: Optional[Path]


@dataclass
class Run:
    root: Path
    http: Http
    options: Options
    log: Callable[[str], None] = print
    today: str = field(default_factory=lambda: dt.date.today().isoformat())
    _cache: Dict[str, Downloaded] = field(default_factory=dict)

    def download(self, image: ArmbianImage, keep: bool) -> Downloaded:
        cached = self._cache.get(image.file_name)
        if cached and (cached.path or not keep):
            return cached
        path = part = sink = None
        if keep:
            folder = self.options.download_dir or (self.root / "images")
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / image.file_name
            part = folder / (image.file_name + ".part")
            sink = part.open("wb")
        self.log(f"  downloading {image.url}")
        try:
            with self.http.open(image.url) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                facts = measure(resp, sink, _progress_printer(total))
                date = _http_date(resp.headers.get("Last-Modified")) or self.today
            if total and facts.size != total:
                raise UpdateError(f"{image.file_name}: got {facts.size} bytes, server said {total}")
            if facts.sha256 != image.sha256:
                raise UpdateError(
                    f"{image.file_name}: sha256 {facts.sha256} does not match Armbian's {image.sha256}"
                )
        except BaseException:
            if sink is not None:
                sink.close()
                part.unlink()
            raise
        if sink is not None:
            sink.close()
            part.replace(path)
        self.log(f"  sha256 OK, {facts.size} bytes, md5 {facts.md5}, unpacked {facts.unpacked_size} bytes")
        result = Downloaded(facts, date, path)
        self._cache[image.file_name] = result
        return result

    def update_target(self, target: Target, helpers: List[dict], list_data: List[dict]) -> List[dict]:
        """Bring one entry up to date. Returns the new list.json rows."""
        entry_path = self.root / "customList" / target.entry
        entry = load_json(entry_path) if entry_path.exists() else None

        image = None
        for link in target.links:
            image = resolve(self.http, link)
            if image:
                break
        if image is None:
            tried = ", ".join(target.links)
            if target.optional:
                self.log(f"{target.key}: Armbian publishes no such image for {BOARD} ({tried}). Skipped.")
                return list_data
            raise UpdateError(f"{target.key}: no Armbian build found at {tried}")

        old = current_image(entry)
        if old and entry and not self.options.force:
            old_version = str(entry.get("version", ""))
            if old_version and version_key(old_version) > version_key(image.version):
                self.log(f"{target.key}: Armbian offers {image.version}, older than {old_version}. Skipped (use --force).")
                return list_data

        mirror = mirror_url(self.options.repo, image)
        has_mirror = self.http.redirect_target(mirror) is not None
        same_file = bool(old and old.get("file_name") == image.file_name and old.get("md5") and entry.get("scripts"))
        needs_upload = self.options.upload and not has_mirror

        cached = self._cache.get(image.file_name)
        if same_file and not self.options.force and not needs_upload:
            facts = FileFacts(old["size"], old["md5"], image.sha256, entry["scripts"][0]["size"])
            date = entry.get("date", self.today)
            # Another entry with the same image (Trixie + OMV 8) can reuse these values.
            self._cache.setdefault(image.file_name, Downloaded(facts, date, None))
        elif cached and not self.options.force and not needs_upload:
            facts, date = cached.facts, cached.date
        else:
            if self.options.dry_run:
                self.log(f"{target.key}: would update {old['file_name'] if old else '(new entry)'} -> {image.file_name}")
                return list_data
            got = self.download(image, keep=needs_upload or self.options.download_dir is not None)
            facts, date = got.facts, got.date
            if needs_upload:
                self.log(f"  uploading to release {release_tag(image)}")
                upload_to_release(self.options.repo, image, got.path)
                has_mirror = True

        url = mirror if has_mirror else image.url
        new_entry = build_entry(
            target, image, facts, url, date, helpers,
            extra_items(self.root, self.options.repo, target), self.options.repo,
        )
        new_list = update_list(list_data, target, new_entry["name"], self.options.repo)

        if new_entry == entry and new_list == list_data:
            self.log(f"{target.key}: up to date ({image.file_name})")
        else:
            change = f"{old['file_name']} -> {image.file_name}" if old and old.get("file_name") != image.file_name else image.file_name
            verb = "would update" if self.options.dry_run else "updated"
            self.log(f"{target.key}: {verb} {target.entry}: {change}")
            if not self.options.dry_run:
                write_json(entry_path, new_entry)
        if not has_mirror:
            self.log(
                f"  note: no copy at {mirror}; the entry uses Armbian's archive URL, which stops working "
                "when Armbian publishes the next build. Run with --upload to keep a copy."
            )
        return new_list

    def run(self) -> int:
        helpers = helper_items(self.root, self.options.repo)
        list_path = self.root / "customList" / "list.json"
        list_data = load_json(list_path)
        original = [dict(r) for r in list_data]
        unknown = set(self.options.only) - {t.key for t in TARGETS}
        if unknown:
            raise UpdateError(f"unknown target(s): {', '.join(sorted(unknown))}")
        failures = 0
        for target in TARGETS:
            if self.options.only and target.key not in self.options.only:
                continue
            try:
                list_data = self.update_target(target, helpers, list_data)
            except UpdateError as err:
                failures += 1
                self.log(f"{target.key}: ERROR {err}")
        if list_data != original and not self.options.dry_run:
            write_json(list_path, list_data)
            self.log("updated customList/list.json")
        return 1 if failures else 0


def _http_date(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    try:
        return email.utils.parsedate_to_datetime(value).date().isoformat()
    except (TypeError, ValueError):
        return None


def _progress_printer(total: int) -> Optional[Callable[[int], None]]:
    if not total or not sys.stderr.isatty():
        return None
    step = max(total // 100, 1)
    state = {"next": 0}

    def show(done: int) -> None:
        if done >= state["next"] or done == total:
            state["next"] = done + step
            sys.stderr.write(f"\r  {done * 100 // total:3d}% of {total // (1 << 20)} MiB")
            if done >= total:
                sys.stderr.write("\n")
            sys.stderr.flush()

    return show


def parse_args(argv: Optional[List[str]] = None) -> Options:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="report what would change; download and write nothing")
    parser.add_argument("--force", action="store_true", help="download and re-measure even if an entry looks current")
    parser.add_argument("--upload", action="store_true", help="copy images that have no GitHub release copy yet to release armbian-<version> (needs gh)")
    parser.add_argument("--download-dir", type=Path, help="keep downloaded images here (default with --upload: images/)")
    parser.add_argument("--only", default="", help="comma-separated targets: " + ", ".join(t.key for t in TARGETS))
    parser.add_argument("--repo", default=REPO, help=f"GitHub repo for raw and release URLs (default {REPO})")
    args = parser.parse_args(argv)
    only = tuple(k.strip() for k in args.only.split(",") if k.strip())
    return Options(args.dry_run, args.force, args.upload, args.download_dir, only, args.repo)


def main(argv: Optional[List[str]] = None) -> int:
    options = parse_args(argv)
    try:
        return Run(ROOT, Http(), options).run()
    except UpdateError as err:
        print(f"ERROR {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
