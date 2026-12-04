# Changing Boot Device Order on Rock 5 ITX

It is possible to change the device boot order (e.g., prioritize NVMe over SD card, or USB over everything) **without reflashing the bootloader**.

The Rock 5 ITX uses the U-Boot bootloader stored on the SPI Flash (`/dev/mtd0`). The boot sequence is controlled by a U-Boot environment variable called `boot_targets`.

## Prerequisite
- **Serial Console**: You need a USB-to-TTL adapter connected to the debug UART pins.
- **OR Keyboard & Monitor**: If your U-Boot version supports video output (EDP/HDMI) and USB keyboard during boot (most modern builds do).

## Procedure (U-Boot Console)

This is the safest method as it interacts directly with the bootloader.

1.  **Reboot the board**.
2.  **Interrupt Boot**: As soon as you see the boot logs (or the logo), press `Ctrl+C` or `Space` repeatedly to stop the autoboot process. You should see a prompt like `=>` or `rock5b #`.
3.  **Check Current Order**:
    Run the following command to see the current order:
    ```bash
    printenv boot_targets
    ```
    *Example output:* `boot_targets=usb0 mmc1 nvme0 nvme1 scsi0 mmc0 pxe dhcp`
    
    *Legend:*
    *   `mmc1`: MicroSD Card
    *   `mmc0`: eMMC (On-board)
    *   `nvme0`: M.2 NVMe SSD
    *   `usb0`: USB Storage
    *   `scsi0`: SATA

4.  **Set New Order**:
    Define your desired order. For example, to boot from **NVMe** first, then **SD Card**, then **USB**:
    ```bash
    setenv boot_targets "nvme0 mmc1 usb0 mmc0"
    ```

5.  **Save Changes**:
    Write the changes to the SPI flash environment sector:
    ```bash
    saveenv
    ```
    *Output should confirm:* `Saving Environment to SPI Flash... OK`

6.  **Boot**:
    Resume the boot process:
    ```bash
    boot
    ```

## Method 3: From the installed OS (removed from the installer)
An earlier version ran `setup_boot_order.sh` from `before.sh`. It was removed because:
- Editing `before.sh` broke its Radxa signature and md5, so Roobi could not verify it.
- The call never ran anyway: `before.sh` only sets `return_value` on failure, so `[ $return_value -eq 0 ]` errors and counts as false.
- It wrote the U-Boot environment at a guessed SPI offset (`0x7C0000`). A wrong offset can overwrite part of the bootloader.

If you want to script it, do it once from the installed OS, after you confirm where the environment really lives (for example with the U-Boot console's `env info`, or Radxa's own `fw_env.config`). Otherwise use the U-Boot console method above.

## How to Revert
To revert the boot order to the factory default, simply **Reinstall the OS** using the standard "Armbian Linux OpenMediaVault included" option (the one *without* "(SATA Boot)" in the name).
This works because the installation process completely rewrites the 16MB SPI Flash, wiping your custom environment settings.

## Notes
- This change persists across reboots.
- This change survives OS reinstallations (as they don't touch the SPI flash).
- If you reflash the SPI bootloader (e.g., using `rkdeveloptool` or `fast_flash_spi.py` from this repo), the environment **will be reset** to defaults.
