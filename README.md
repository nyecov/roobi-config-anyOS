# AnyRoobi

## Project Goal
The resource to provide a platform to add **any OS** to a custom list, simplifying the process of expanding the operating system choices for Roobi-compatible devices.

While initially created to decouple the lifecycle of the Radxa Rock 5 ITX board from official repositories, this project serves as a template and toolset for anyone wishing to curate their own OS catalogs.

It serves as a self-contained "Custom Image Source" for the Roobi OS installer.

## Context
**This repository exists as a "Time Capsule" for myself.**

I own a **Radxa Rock 5 ITX (16GB RAM) v1.11 model**. The primary purpose of this project is to ensure that years from now—when links have rotted, wikis have moved, and my memory has faded—I can still perform a clean, working installation of my preferred OS on this specific hardware. All necessary scripts, bootloaders, and logic are archived here to withstand the test of time.

> **Disclaimer**: While I have forked key repositories (like [Docs](https://github.com/nyecov/radxa-docs-fork) and [BSP](https://github.com/nyecov/radxa-bsp)) to safeguard them, **always use the [Official Radxa Repositories](https://github.com/radxa-docs) and [Wiki](https://radxa.com/products/rock5/5itx/#documentation) for the most up-to-date information.** My forks are static snapshots and are not promised to stay in sync.

## How to Use
1.  In the Roobi Installer interface, look for "Advanced Features" or "Settings".
2.  Find the option to add a **Custom Image Source**.
3.  Input the raw URL to the `list.json` file in this repository:
    ```
    https://raw.githubusercontent.com/nyecov/roobi-config-anyOS/main/customList/list.json
    ```
4.  The custom OS entries will now appear in your installation list.
    > **Entries** (all Armbian, vendor kernel 6.1, minimal images):
    > *   **Armbian Debian 13 Trixie minimal**: the newest Armbian Trixie build.
    > *   **Armbian Ubuntu 26.04 minimal**: the newest Armbian Ubuntu 26.04 (Resolute) build.
    > *   **Armbian Trixie + OMV 8 (installs on first boot)**: the Trixie image plus an `after.sh` that queues the [omv-extras OpenMediaVault 8 installer](https://wiki.omv-extras.org/doku.php?id=omv8:armbian_trixie_install) for the first boot. Needs wired internet; takes up to 30 minutes and reboots twice. Log: `/var/log/roobi-omv8-install.log`. Experimental: not yet tested on the board.
    > *   **Armbian OMV 7 preinstalled (Bookworm, Time Capsule)**: Armbian 25.11.1 Bookworm with OMV 7 preinstalled, pinned in this repo's v1.2.1 GitHub Release. Never changes.
    > *   **Armbian OMV preinstalled** appears only if Armbian publishes an OMV image for the Rock 5 ITX again (OMV 8 needs Trixie; Armbian's last OMV image was 25.11.1 Bookworm).
    >
    > Versions, sizes and checksums come from `tools/update_images.py` (see [Updating to the newest Armbian builds](#updating-to-the-newest-armbian-builds)).

> **Byte-exact assets**: `before.sh`, `fast_flash_spi.py`, `spi_image.xz` and the U-Boot debs are Radxa's original files (pinned in `tools/radxa_helpers.json`). Their md5 and Radxa signatures only match the exact bytes, so `.gitattributes` stops git from changing line endings. Do not edit them.

> **One URL per file**: Roobi treats several `urls` on one download item as chunks of a single file and joins them, so never add a second "mirror" URL. It breaks the size and md5 check.

## Hardware Guides
*   **[Changing Boot Order](BOOT_ORDER.md)**: How to prioritize NVMe, SD, or USB boot without reflashing the loader.

## Repository Maintenance
*   **[Signing Guide](SIGNING.md)**: How to sign assets you author.

### Updating to the newest Armbian builds
Roobi needs the exact size and md5 of every file and the unpacked size of the image, so an entry cannot simply point at Armbian's "latest" link. Run the updater by hand instead (Python 3.8+, no extra packages):

```bash
python3 tools/update_images.py --dry-run   # show what changed upstream, touch nothing
python3 tools/update_images.py             # rewrite the entries that changed
python3 tools/update_images.py --upload    # also copy new images to a GitHub release (needs gh, signed in)
```

For each entry it follows Armbian's download link for the Rock 5 ITX (`Trixie_vendor_minimal`, `Resolute_vendor_minimal`, `Trixie_vendor_minimal-omv`, `Bookworm_vendor_minimal-omv`). If the build changed, it downloads the image once, checks it against Armbian's sha256, and writes the file name, URL, size, md5, unpacked size, version and date into the entry and `customList/list.json`. Entries already on the newest build are left alone and nothing is downloaded. Then review the diff, commit and push to `main`; Roobi reads the new catalog the next time it loads the list.

Armbian's archive keeps only the newest build, so an entry that points at it breaks when Armbian publishes the next one. `--upload` keeps a copy in this repo's release `armbian-<version>` (downloads go to `images/`, which git ignores), and the entry then points at that copy. Without it, the script says which entries still depend on Armbian's archive.

Other options: `--only trixie,resolute,trixie-omv8,omv` limits the run, `--force` downloads and re-measures anyway, `--download-dir DIR` keeps the downloaded images. Tests: `python3 -m unittest discover -s tools/tests`.

## Documentation
For detailed guides on how this repository works, how to build custom assets, and troubleshooting, please visit the **[Project Wiki](https://github.com/nyecov/roobi-config-anyOS/wiki)**.

---

## Transparency & Specifications

### Build Context
This build is designed for my homelabbing hobby and as a self-hosted NAS. All components were purchased from AliExpress with personal funds based on their specifications. **I am not sponsored by Radxa.**

**Hardware Inventory:**
*   **Board**: Radxa ROCK 5 ITX (16GB RAM)
*   **Cooling**: Radxa Heatsink 8418B
*   **Power**: Radxa Power DC12 60W
*   **Storage Expansion**: Radxa M.2 to 6x SATA Adapter

### Attribution
This repository was generated and structured with the assistance of **Antigravity** to accelerate development time.

<p align="center">
  <a href="https://ko-fi.com/R6R81SBTTL">
    <img src="https://ko-fi.com/img/githubbutton_sm.svg" alt="ko-fi" />
  </a>
</p>
