"""Offline tests for tools/update_images.py and the catalog it writes.

Run from the repository root:  python3 -m unittest discover -s tools/tests -v
"""
from __future__ import annotations

import hashlib
import io
import json
import lzma
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent.parent
REPO_ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))

import update_images as ui  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
ARMBIAN = json.loads((FIXTURES / "armbian_rock-5-itx_2026-12-05.json").read_text())
LAST_MODIFIED = "Wed, 25 Nov 2026 17:18:00 GMT"


class FakeResponse(io.BytesIO):
    def __init__(self, data: bytes, headers: dict) -> None:
        super().__init__(data)
        self.headers = headers


class FakeHttp:
    """Serves redirects, text files and image bytes from dicts; records downloads."""

    def __init__(self, redirects=None, texts=None, files=None) -> None:
        self.redirects = dict(redirects or {})
        self.texts = dict(texts or {})
        self.files = dict(files or {})
        self.opened = []

    def redirect_target(self, url):
        return self.redirects.get(url)

    def get_text(self, url):
        if url not in self.texts:
            raise ui.UpdateError(f"GET {url}: HTTP 404")
        return self.texts[url]

    def open(self, url):
        if url not in self.files:
            raise ui.UpdateError(f"GET {url}: HTTP 404")
        self.opened.append(url)
        data = self.files[url]
        return FakeResponse(data, {"Content-Length": str(len(data)), "Last-Modified": LAST_MODIFIED})


def fake_image(seed: str, size: int = 300_000) -> tuple:
    raw = (seed.encode() * (size // len(seed) + 1))[:size]
    return raw, lzma.compress(raw, format=lzma.FORMAT_XZ)


def publish(http: FakeHttp, link: str, file_name: str, xz: bytes) -> None:
    """Make FakeHttp answer like dl.armbian.com does for a published build."""
    http.redirects[f"https://dl.armbian.com/rock-5-itx/{link}"] = (
        f"https://mirror.example/dl/rock-5-itx/archive/{file_name}"
    )
    http.texts[f"https://dl.armbian.com/rock-5-itx/{link}.sha"] = (
        f"{hashlib.sha256(xz).hexdigest()} {file_name}\n"
    )
    http.files[f"https://dl.armbian.com/rock-5-itx/archive/{file_name}"] = xz


def unpublished(http: FakeHttp, link: str) -> None:
    """dl.armbian.com passes unknown names through to a mirror path."""
    http.redirects[f"https://dl.armbian.com/rock-5-itx/{link}"] = f"https://mirror.example/dl/rock-5-itx/{link}"


def urls_of(item: dict) -> list:
    urls = item["urls"]
    return [urls] if isinstance(urls, str) else urls


class ParsingTests(unittest.TestCase):
    def test_armbian_names(self):
        parts = ui.parse_armbian_name("Armbian_26.11.3_Rock-5-itx_trixie_vendor_6.1.172_minimal.img.xz")
        self.assertEqual(
            parts,
            {"version": "26.11.3", "board": "Rock-5-itx", "distro": "trixie", "branch": "vendor",
             "kernel": "6.1.172", "variant": "minimal"},
        )
        omv = ui.parse_armbian_name("Armbian_25.11.1_Rock-5-itx_bookworm_vendor_6.1.115-omv_minimal.img.xz")
        self.assertEqual((omv["distro"], omv["kernel"], omv["variant"]), ("bookworm", "6.1.115-omv", "minimal"))
        desktop = ui.parse_armbian_name("Armbian_26.11.3_Rock-5-itx_resolute_vendor_6.1.172_kde-plasma_desktop.img.xz")
        self.assertEqual(desktop["variant"], "kde-plasma_desktop")

    def test_every_name_in_the_archive_listing_parses(self):
        for name in ARMBIAN["archive_listing"]:
            self.assertIsNotNone(ui.parse_armbian_name(name), name)

    def test_non_armbian_names(self):
        for name in ("Trixie_vendor_minimal-omv", "Trixie_vendor_server", "", "Armbian_26.11.3.img.xz",
                     "Armbian_26.11.3_Rock-5-itx_trixie_vendor_6.1.172_minimal.img.xz.sha"):
            self.assertIsNone(ui.parse_armbian_name(name), name)

    def test_sha_file(self):
        text = ARMBIAN["sha"]["https://dl.armbian.com/rock-5-itx/Trixie_vendor_minimal.sha"]
        digest, name = ui.parse_sha_file(text)
        self.assertEqual(digest, "145164a780570e000c026f7e7aef17243530e4dca365d1fafe30f68cdd71b1b8")
        self.assertEqual(name, "Armbian_26.11.3_Rock-5-itx_trixie_vendor_6.1.172_minimal.img.xz")
        self.assertEqual(ui.parse_sha_file("A" * 64 + " *x.img.xz"), ("a" * 64, "x.img.xz"))
        self.assertEqual(ui.parse_sha_file("b" * 64), ("b" * 64, None))
        for bad in ("", "<html>404</html>", "abc file"):
            with self.assertRaises(ui.UpdateError):
                ui.parse_sha_file(bad)

    def test_version_order(self):
        self.assertLess(ui.version_key("26.8.1"), ui.version_key("26.11.3"))
        self.assertLess(ui.version_key("25.11.1"), ui.version_key("26.2.0-trunk.103"))
        self.assertEqual(ui.version_key("26.11.3"), (26, 11, 3))


class XzTests(unittest.TestCase):
    def test_single_stream(self):
        raw, xz = fake_image("abc", 3_000_000)
        facts = ui.measure(io.BytesIO(xz))
        self.assertEqual(facts.unpacked_size, len(raw))
        self.assertEqual(facts.size, len(xz))
        self.assertEqual(facts.md5, hashlib.md5(xz).hexdigest())
        self.assertEqual(facts.sha256, hashlib.sha256(xz).hexdigest())

    def test_concatenated_streams_with_padding(self):
        raw1, xz1 = fake_image("one", 1_500_000)
        raw2, xz2 = fake_image("two", 700_001)
        data = xz1 + b"\0" * 8 + xz2
        counter = ui.XzSizeCounter()
        for i in range(0, len(data), 4096):  # small pieces cross stream borders
            counter.feed(data[i:i + 4096])
        self.assertEqual(counter.finish(), len(raw1) + len(raw2))
        self.assertEqual(counter.streams, 2)

    def test_sink_gets_every_byte(self):
        _, xz = fake_image("sink")
        sink = io.BytesIO()
        ui.measure(io.BytesIO(xz), sink)
        self.assertEqual(sink.getvalue(), xz)

    def test_cut_off_file(self):
        _, xz = fake_image("cut")
        with self.assertRaises(ui.UpdateError):
            ui.measure(io.BytesIO(xz[:-20]))

    def test_corrupt_file(self):
        _, xz = fake_image("bad")
        broken = xz[:40] + bytes(b ^ 0xFF for b in xz[40:80]) + xz[80:]
        with self.assertRaises(ui.UpdateError):
            ui.measure(io.BytesIO(broken))

    def test_not_xz(self):
        with self.assertRaises(ui.UpdateError):
            ui.measure(io.BytesIO(b"<html>Not found</html>"))


class ResolveTests(unittest.TestCase):
    def setUp(self):
        self.http = FakeHttp(ARMBIAN["redirects"], ARMBIAN["sha"])

    def test_published_build(self):
        image = ui.resolve(self.http, "Trixie_vendor_minimal")
        self.assertEqual(image.file_name, "Armbian_26.11.3_Rock-5-itx_trixie_vendor_6.1.172_minimal.img.xz")
        self.assertEqual((image.version, image.distro, image.branch, image.kernel), ("26.11.3", "trixie", "vendor", "6.1.172"))
        self.assertEqual(image.url, "https://dl.armbian.com/rock-5-itx/archive/" + image.file_name)
        self.assertEqual(image.sha256, "145164a780570e000c026f7e7aef17243530e4dca365d1fafe30f68cdd71b1b8")

    def test_unknown_link_means_not_published(self):
        for link in ("Trixie_vendor_minimal-omv", "Bookworm_vendor_minimal-omv", "Trixie_vendor_server"):
            self.assertIsNone(ui.resolve(self.http, link), link)
        self.assertIsNone(ui.resolve(FakeHttp(), "Trixie_vendor_minimal"))

    def test_sha_for_another_build(self):
        self.http.texts["https://dl.armbian.com/rock-5-itx/Trixie_vendor_minimal.sha"] = (
            "0" * 64 + " Armbian_26.11.2_Rock-5-itx_trixie_vendor_6.1.170_minimal.img.xz\n"
        )
        with self.assertRaises(ui.UpdateError):
            ui.resolve(self.http, "Trixie_vendor_minimal")


class RunTests(unittest.TestCase):
    """Runs the updater against a copy of the repo with a fake Armbian."""

    TRIXIE = "Armbian_26.11.3_Rock-5-itx_trixie_vendor_6.1.172_minimal.img.xz"
    RESOLUTE = "Armbian_26.11.3_Rock-5-itx_resolute_vendor_6.1.172_minimal.img.xz"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for rel in ("tools/radxa_helpers.json", "customList/list.json",
                    "customList/Armbian_Rock-5-itx_OMV_Archive.json", "customList/assets/omv8/after.sh"):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO_ROOT / rel, self.root / rel)
        for helper in json.loads((REPO_ROOT / "tools/radxa_helpers.json").read_text())["helpers"]:
            (self.root / helper["path"]).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO_ROOT / helper["path"], self.root / helper["path"])
        # Start from the catalog as PR 1 had it: only the Trixie entry and the Time Capsule.
        (self.root / "customList/list.json").write_text(json.dumps([
            {"uuid": "c1fcf90fc85a450e85d1ae35628dece5", "name": "Armbian Trixie minimal (OMV 8 base)",
             "url": ui.raw_url(ui.REPO, "customList/Armbian_Rock-5-itx_Trixie.json")},
            {"uuid": "c1fcf90fc85a450e85d1ae35628dece3", "name": "Armbian OMV (Time Capsule)",
             "url": ui.raw_url(ui.REPO, "customList/Armbian_Rock-5-itx_OMV_Archive.json")},
        ], indent=4))
        self.trixie_raw, self.trixie_xz = fake_image("trixie")
        self.resolute_raw, self.resolute_xz = fake_image("resolute", 400_000)
        self.http = FakeHttp()
        publish(self.http, "Trixie_vendor_minimal", self.TRIXIE, self.trixie_xz)
        publish(self.http, "Resolute_vendor_minimal", self.RESOLUTE, self.resolute_xz)
        unpublished(self.http, "Trixie_vendor_minimal-omv")
        unpublished(self.http, "Bookworm_vendor_minimal-omv")
        self.logs = []

    def tearDown(self):
        self.tmp.cleanup()

    def run_updater(self, **options) -> int:
        run = ui.Run(self.root, self.http, ui.Options(**options), log=self.logs.append, today="2026-12-05")
        return run.run()

    def entry(self, name: str) -> dict:
        return json.loads((self.root / "customList" / name).read_text())

    def listing(self) -> list:
        return json.loads((self.root / "customList/list.json").read_text())

    def test_first_run_writes_entries(self):
        self.assertEqual(self.run_updater(), 0, self.logs)
        self.assertEqual(
            [row["uuid"][-2:] for row in self.listing()], ["e5", "e6", "e7", "e3"],
            "new rows go after the managed rows, the Time Capsule stays last",
        )
        trixie = self.entry("Armbian_Rock-5-itx_Trixie.json")
        image = trixie["download"][-1]
        self.assertEqual(image["file_name"], self.TRIXIE)
        self.assertEqual(image["size"], len(self.trixie_xz))
        self.assertEqual(image["md5"], hashlib.md5(self.trixie_xz).hexdigest())
        self.assertEqual(urls_of(image), ["https://dl.armbian.com/rock-5-itx/archive/" + self.TRIXIE])
        self.assertEqual(trixie["scripts"], [{"type": "auto", "text": "start", "size": len(self.trixie_raw)}])
        self.assertEqual((trixie["version"], trixie["date"]), ("26.11.3", "2026-11-25"))
        self.assertEqual([d["file_name"] for d in trixie["download"][:5]],
                         ["before.sh", "fast_flash_spi.py", "spi_image.xz",
                          "u-boot-rknext_2017.09-27-44733d4_arm64.deb", "u-boot-rock-5-itx_2017.09-27-e7f57d7_all.deb"])

        resolute = self.entry("Armbian_Rock-5-itx_Resolute.json")
        self.assertEqual(resolute["name"], "Armbian Ubuntu 26.04 minimal")
        self.assertIn("Ubuntu 26.04 Resolute", resolute["description"]["en"])
        self.assertEqual(resolute["scripts"][0]["size"], len(self.resolute_raw))

        omv8 = self.entry("Armbian_Rock-5-itx_Trixie_OMV8.json")
        after = next(d for d in omv8["download"] if d["file_name"] == "after.sh")
        after_bytes = (self.root / "customList/assets/omv8/after.sh").read_bytes()
        self.assertEqual((after["size"], after["md5"]), (len(after_bytes), hashlib.md5(after_bytes).hexdigest()))
        self.assertEqual(urls_of(after), [ui.raw_url(ui.REPO, "customList/assets/omv8/after.sh")])
        self.assertEqual(omv8["download"][-1], image, "same Trixie image as the plain entry")

        self.assertFalse((self.root / "customList/Armbian_Rock-5-itx_OMV.json").exists())
        self.assertEqual(len(self.http.opened), 2, "the shared Trixie image is downloaded once")
        for name in ("Armbian_Rock-5-itx_Trixie.json", "Armbian_Rock-5-itx_Resolute.json",
                     "Armbian_Rock-5-itx_Trixie_OMV8.json"):
            for item in self.entry(name)["download"]:
                self.assertEqual(len(urls_of(item)), 1, f"{name}: {item['file_name']}")
            self.assertEqual(self.entry(name)["uuid"], next(r for r in self.listing() if r["url"].endswith(name))["uuid"])

    def test_second_run_downloads_nothing(self):
        self.run_updater()
        before = {p.name: p.read_bytes() for p in (self.root / "customList").glob("*.json")}
        self.http.opened.clear()
        self.logs.clear()
        self.assertEqual(self.run_updater(), 0)
        self.assertEqual(self.http.opened, [])
        self.assertEqual(before, {p.name: p.read_bytes() for p in (self.root / "customList").glob("*.json")})
        self.assertTrue(any("up to date" in line for line in self.logs), self.logs)

    def test_new_entry_reuses_values_of_a_current_entry(self):
        self.run_updater(only=("trixie",))
        omv8_path = self.root / "customList/Armbian_Rock-5-itx_Trixie_OMV8.json"
        self.assertFalse(omv8_path.exists())
        self.http.opened.clear()
        self.assertEqual(self.run_updater(only=("trixie", "trixie-omv8")), 0, self.logs)
        self.assertEqual(self.http.opened, [], "the Trixie entry already has size, md5 and unpacked size")
        self.assertEqual(self.entry("Armbian_Rock-5-itx_Trixie_OMV8.json")["download"][-1],
                         self.entry("Armbian_Rock-5-itx_Trixie.json")["download"][-1])

    def test_force_downloads_shared_image_once(self):
        self.run_updater()
        self.http.opened.clear()
        self.assertEqual(self.run_updater(force=True), 0)
        self.assertEqual(sorted(self.http.opened), sorted(
            ["https://dl.armbian.com/rock-5-itx/archive/" + self.TRIXIE,
             "https://dl.armbian.com/rock-5-itx/archive/" + self.RESOLUTE]))

    def test_new_armbian_release(self):
        self.run_updater()
        newer = "Armbian_26.11.4_Rock-5-itx_trixie_vendor_6.1.173_minimal.img.xz"
        raw, xz = fake_image("newer", 350_000)
        publish(self.http, "Trixie_vendor_minimal", newer, xz)
        self.assertEqual(self.run_updater(only=("trixie",)), 0)
        trixie = self.entry("Armbian_Rock-5-itx_Trixie.json")
        self.assertEqual((trixie["version"], trixie["download"][-1]["file_name"]), ("26.11.4", newer))
        self.assertEqual(trixie["scripts"][0]["size"], len(raw))
        self.assertEqual(self.entry("Armbian_Rock-5-itx_Trixie_OMV8.json")["version"], "26.11.3", "--only limits the run")

    def test_mirror_copy_is_preferred(self):
        self.run_updater()
        self.http.opened.clear()
        mirror = f"https://github.com/{ui.REPO}/releases/download/armbian-26.11.3/{self.TRIXIE}"
        self.http.redirects[mirror] = "https://release-assets.example/x"
        self.assertEqual(self.run_updater(), 0)
        self.assertEqual(urls_of(self.entry("Armbian_Rock-5-itx_Trixie.json")["download"][-1]), [mirror])
        self.assertEqual(self.http.opened, [], "a URL change alone needs no download")

    def test_upload_keeps_file_and_uses_mirror(self):
        calls = []
        with mock.patch.object(ui, "upload_to_release", lambda repo, image, path: calls.append((image.file_name, path))):
            self.assertEqual(self.run_updater(upload=True, only=("trixie",)), 0, self.logs)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1].read_bytes(), self.trixie_xz)
        self.assertEqual(calls[0][1].parent, self.root / "images")
        url = urls_of(self.entry("Armbian_Rock-5-itx_Trixie.json")["download"][-1])[0]
        self.assertTrue(url.startswith(f"https://github.com/{ui.REPO}/releases/download/armbian-26.11.3/"), url)

    def test_omv_image_appears(self):
        omv = "Armbian_26.11.3_Rock-5-itx_bookworm_vendor_6.1.172-omv_minimal.img.xz"
        _, xz = fake_image("omv")
        publish(self.http, "Bookworm_vendor_minimal-omv", omv, xz)
        self.assertEqual(self.run_updater(), 0, self.logs)
        entry = self.entry("Armbian_Rock-5-itx_OMV.json")
        self.assertEqual(entry["name"], "Armbian OMV 7 preinstalled (Debian 12 Bookworm)")
        self.assertEqual([row["uuid"][-2:] for row in self.listing()], ["e5", "e6", "e7", "e8", "e3"])

    def test_trixie_omv_wins_over_bookworm(self):
        _, xz7 = fake_image("omv7")
        _, xz8 = fake_image("omv8")
        publish(self.http, "Bookworm_vendor_minimal-omv", "Armbian_26.11.3_Rock-5-itx_bookworm_vendor_6.1.172-omv_minimal.img.xz", xz7)
        publish(self.http, "Trixie_vendor_minimal-omv", "Armbian_26.11.3_Rock-5-itx_trixie_vendor_6.1.172-omv_minimal.img.xz", xz8)
        self.run_updater(only=("omv",))
        self.assertEqual(self.entry("Armbian_Rock-5-itx_OMV.json")["name"], "Armbian OMV 8 preinstalled (Debian 13 Trixie)")

    def test_bad_download_leaves_entry_alone(self):
        before = (self.root / "customList/list.json").read_bytes()
        self.http.texts["https://dl.armbian.com/rock-5-itx/Resolute_vendor_minimal.sha"] = "0" * 64 + " " + self.RESOLUTE
        self.assertEqual(self.run_updater(only=("resolute",)), 1)
        self.assertFalse((self.root / "customList/Armbian_Rock-5-itx_Resolute.json").exists())
        self.assertEqual((self.root / "customList/list.json").read_bytes(), before)
        self.assertTrue(any("does not match Armbian" in line for line in self.logs), self.logs)

    def test_bad_download_leaves_no_partial_file(self):
        self.http.texts["https://dl.armbian.com/rock-5-itx/Resolute_vendor_minimal.sha"] = "0" * 64 + " " + self.RESOLUTE
        with mock.patch.object(ui, "upload_to_release") as upload:
            self.assertEqual(self.run_updater(upload=True, only=("resolute",)), 1)
        upload.assert_not_called()
        self.assertEqual(list((self.root / "images").iterdir()), [])

    def test_missing_build_is_an_error_for_required_targets(self):
        unpublished(self.http, "Resolute_vendor_minimal")
        self.assertEqual(self.run_updater(only=("resolute",)), 1)

    def test_dry_run_writes_nothing(self):
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(self.run_updater(dry_run=True), 0)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
        self.assertEqual(self.http.opened, [])

    def test_never_goes_back_a_version(self):
        self.run_updater()
        publish(self.http, "Trixie_vendor_minimal", "Armbian_26.8.1_Rock-5-itx_trixie_vendor_6.1.160_minimal.img.xz", fake_image("old")[1])
        self.run_updater(only=("trixie",))
        self.assertEqual(self.entry("Armbian_Rock-5-itx_Trixie.json")["version"], "26.11.3")

    def test_changed_helper_stops_the_run(self):
        path = self.root / "customList/assets/linux/fast_flash_spi.py"
        path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
        with self.assertRaises(ui.UpdateError) as caught:
            self.run_updater()
        self.assertIn("fast_flash_spi.py is not Radxa's original", str(caught.exception))

    def test_unknown_target(self):
        with self.assertRaises(ui.UpdateError):
            self.run_updater(only=("bullseye",))


class CatalogTests(unittest.TestCase):
    """Checks the real catalog in customList/."""

    @classmethod
    def setUpClass(cls):
        cls.helpers = json.loads((REPO_ROOT / "tools/radxa_helpers.json").read_text())["helpers"]
        cls.entries = {p.name: json.loads(p.read_text()) for p in (REPO_ROOT / "customList").glob("*.json")
                       if p.name != "list.json"}
        cls.listing = json.loads((REPO_ROOT / "customList/list.json").read_text())

    def test_one_url_per_download_item(self):
        # Roobi joins several URLs as chunks of one file, so a mirror URL breaks the md5.
        for name, entry in self.entries.items():
            for item in entry["download"]:
                self.assertEqual(len(urls_of(item)), 1, f"{name}: {item['file_name']}")

    def test_helpers_are_radxa_originals(self):
        by_name = {h["file_name"]: h for h in self.helpers}
        for helper in self.helpers:
            data = (REPO_ROOT / helper["path"]).read_bytes()
            self.assertEqual((len(data), hashlib.md5(data).hexdigest()), (helper["size"], helper["md5"]), helper["path"])
        for name, entry in self.entries.items():
            for item in entry["download"]:
                if item["file_name"] in by_name:
                    expected = by_name[item["file_name"]]
                    self.assertEqual((item["size"], item["md5"], item["sig"]),
                                     (expected["size"], expected["md5"], expected["sig"]), f"{name}: {item['file_name']}")

    def test_repo_files_match_their_entries(self):
        prefix = ui.raw_url(ui.REPO, "")
        for name, entry in self.entries.items():
            for item in entry["download"]:
                url = urls_of(item)[0]
                if url.startswith(prefix):
                    data = (REPO_ROOT / url[len(prefix):]).read_bytes()
                    self.assertEqual((item["size"], item["md5"]), (len(data), hashlib.md5(data).hexdigest()),
                                     f"{name}: {item['file_name']} (run tools/update_images.py after editing it)")

    def test_list_rows_match_entries(self):
        prefix = ui.raw_url(ui.REPO, "customList/")
        self.assertEqual(len({r["uuid"] for r in self.listing}), len(self.listing))
        for row in self.listing:
            self.assertTrue(row["url"].startswith(prefix), row["url"])
            entry = self.entries[row["url"][len(prefix):]]
            self.assertEqual((entry["uuid"], entry["name"]), (row["uuid"], row["name"]))
            self.assertEqual(entry["script_version"], "1")
            self.assertEqual(sum(1 for d in entry["download"] if ui.is_image(d)), 1)
            self.assertEqual(entry["scripts"][0]["type"], "auto")


class AfterShTests(unittest.TestCase):
    PATH = REPO_ROOT / "customList/assets/omv8/after.sh"

    def render(self, disk: str) -> str:
        # Roobi formats script text like str.format with the single parameter "disk".
        return self.PATH.read_text().format(disk=disk)

    def test_renders_with_only_the_disk_parameter(self):
        text = self.render("/dev/nvme0n1")
        self.assertIn('disk="/dev/nvme0n1"', text)
        self.assertNotIn("{", text)
        self.assertNotIn("}", text)

    def test_bash_syntax(self):
        for disk in ("/dev/nvme0n1", "/dev/sda"):
            subprocess.run(["bash", "-n"], input=self.render(disk), text=True, check=True)

    @unittest.skipIf(shutil.which("shellcheck") is None, "shellcheck not installed")
    def test_shellcheck(self):
        subprocess.run(["shellcheck", "-s", "bash", "-"], input=self.render("/dev/sda"), text=True, check=True)

    @unittest.skipIf(shutil.which("shellcheck") is None, "shellcheck not installed")
    def test_shellcheck_first_boot_script(self):
        text = self.PATH.read_text()
        body = re.search(r"<<'SCRIPT'\n(.*?)\nSCRIPT\n", text, re.S).group(1)
        subprocess.run(["shellcheck", "-s", "bash", "-"], input=body + "\n", text=True, check=True)

    def test_lf_line_endings(self):
        self.assertNotIn(b"\r", self.PATH.read_bytes())


if __name__ == "__main__":
    unittest.main()
