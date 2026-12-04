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
    > **Entries**:
    > *   **Armbian Trixie minimal (OMV 8 base)**: Armbian 26.11.3, Debian 13, vendor kernel 6.1.172, pinned by filename and md5. After first boot install OpenMediaVault 8 with `armbian-config --cmd OMV001`.
    > *   **Armbian OMV (Time Capsule)**: Armbian 25.11.1 Bookworm with OMV 7 preloaded, from this repo's v1.2.1 GitHub Release.
    >
    > Armbian no longer builds the Bookworm OMV image (`Bookworm_vendor_minimal-omv` returns 404 since late 2026), so the old live entry and its "SATA Boot" twin were removed.

> **Byte-exact assets**: `before.sh`, `fast_flash_spi.py`, `spi_image.xz` and the U-Boot debs are Radxa's original files. Their md5 and Radxa signatures only match the exact bytes, so `.gitattributes` stops git from changing line endings. Do not edit them; each entry lists Radxa's URL first and this repo as a mirror.

## Hardware Guides
*   **[Changing Boot Order](BOOT_ORDER.md)**: How to prioritize NVMe, SD, or USB boot without reflashing the loader.

## Repository Maintenance
*   **[Signing Guide](SIGNING.md)**: How to sign your custom assets (required if you fork this repo).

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
