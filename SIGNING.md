# Signing Guide

Roobi entries can carry a `sig` (RSA signature) next to each file's `md5`. Radxa's own entries sign their helper scripts but not the OS images. Whether Roobi checks `sig`, and which public key it trusts, is not documented and has not been tested on the board.

## 1. When is this needed?

- **Radxa's helper files** (`before.sh`, `fast_flash_spi.py`, `spi_image.xz` and the two U-Boot debs) are byte-identical copies of Radxa's originals and keep Radxa's signatures. Never edit or re-sign them; `tools/update_signatures.py` skips them.
- **Files you author** (for example `customList/assets/omv8/after.sh`) have no Radxa signature. They ship without a `sig`. If Roobi turns out to require one, sign them with your own key as below and configure Roobi to trust that key.

## 2. Automated Signing (Recommended)

This repository includes a tool to automate the process.

### Step 1: Generate Keypair & Sign
Run the update tool:
```bash
./tools/update_signatures.py
```
- If `private.pem` is missing, it will generate a new RSA-2048 keypair for you.
- It will scan all JSON files and re-calculate the MD5, Size, and Signature for every local asset except Radxa's helper files.
- It will verify that `private.pem` is added to `.gitignore`.
- **Output**: It will display your **Public Key** at the end.

### Step 2: Configure Roobi

To make your Roobi device trust your new signatures, you must add your **Public Key** to the device.

1.  **SSH into your Roobi device**.
2.  **Locate the existing public key**. Roobi typically stores this in the application directory or system configuration.
    - Try running: `find /opt /etc /usr -name "*.pem"` or look for `public_key` in the settings.
3.  **Replace or Add your Key**.
    - Overwrite the existing `public.pem` (or equivalent) with the content of your new key (displayed by the `update_signatures.py` tool).
    - If there is a configuration file listing trusted keys, add yours to the list.
4.  **Restart Roobi** to apply changes.

## 3. Manual Signing

If you prefer to sign files manually (e.g., for a specific single file):

**Format**: RSA-2048 (SHA256), Base64 encoded.

```bash
# 1. Generate Signature
openssl dgst -sha256 -sign private.pem -out signature.bin path/to/file

# 2. Encode to Base64 (copy this output to JSON "sig" field)
base64 -w 0 signature.bin
```

## 4. Key Security

*   **`private.pem`**: NEVER commit this file. Keep it safe on your local machine.
*   **`public.pem`**: This can be shared or committed if necessary, but Roobi needs the content of this key.
