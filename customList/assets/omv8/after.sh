#!/bin/bash
# Roobi after.sh for the entry "Armbian Trixie + OMV 8 (installs on first boot)".
#
# Roobi runs this after it has written the Armbian Trixie image to the target
# disk. It adds a one-shot service to the new system. On first boot that
# service installs OpenMediaVault 8 with the omv-extras scripts, in the steps
# of the omv-extras guide "Installing OMV8 on Armbian Trixie":
# https://wiki.omv-extras.org/doku.php?id=omv8:armbian_trixie_install
#
# Roobi treats this file as a template, like Python's str.format: it puts the
# target disk in place of the disk parameter below. Any other curly brace
# breaks that, so this file uses none (no shell functions, no awk actions, no
# braced variables). tools/tests checks this.
set -e

disk="{disk}"
echo "Queueing the OpenMediaVault 8 install on $disk"

sync
partprobe "$disk" || true
udevadm settle || true

# Armbian labels its root file system armbi_root. Fall back to the last partition.
root_part=""
for part in $(lsblk -lnpo NAME,TYPE "$disk" | awk '$2 == "part"' | cut -d ' ' -f 1); do
    if [ "$(blkid -p -s LABEL -o value "$part" 2>/dev/null)" = "armbi_root" ]; then
        root_part="$part"
    fi
done
if [ -z "$root_part" ]; then
    root_part=$(lsblk -lnpo NAME,TYPE "$disk" | awk '$2 == "part"' | cut -d ' ' -f 1 | tail -n 1)
fi
if [ -z "$root_part" ]; then
    echo "No partition found on $disk" >&2
    exit 1
fi

mnt=$(mktemp -d)
mount "$root_part" "$mnt"
trap 'umount "$mnt" || true; rmdir "$mnt" || true' EXIT

if ! grep -q '^VERSION_CODENAME=trixie' "$mnt/etc/os-release"; then
    echo "$root_part does not hold Debian Trixie; OMV 8 needs Trixie. Not queueing the install." >&2
    exit 1
fi

install -d -m 0755 "$mnt/usr/local/sbin" "$mnt/etc/systemd/system/multi-user.target.wants"

cat > "$mnt/usr/local/sbin/roobi-omv8-install" <<'SCRIPT'
#!/bin/bash
# Installs OpenMediaVault 8 once, on first boot. Added by the Roobi entry
# "Armbian Trixie + OMV 8". Follows the omv-extras guide:
# https://wiki.omv-extras.org/doku.php?id=omv8:armbian_trixie_install
# Boot 1: apt upgrade, omv-extras preinstall, reboot.
# Boot 2: omv-extras install, which reboots when it is done.
# Boot 3: marks the job done and disables the service.
set -eu
state=/var/lib/roobi-omv8
scripts=https://github.com/OpenMediaVault-Plugin-Developers/installScript/raw/master
mkdir -p "$state"
exec >> /var/log/roobi-omv8-install.log 2>&1
echo "=== $(date -Is) roobi-omv8-install"

if dpkg -s openmediavault > /dev/null 2>&1; then
    echo "OpenMediaVault is installed. Web UI login: admin / openmediavault"
    touch "$state/done"
    systemctl disable roobi-omv8-install.service || true
    exit 0
fi
if [ -e "$state/install-started" ]; then
    echo "The OMV installer ran but openmediavault is not installed. Not retrying."
    echo "To try by hand: wget -O - $scripts/install | sudo bash"
    touch "$state/done"
    systemctl disable roobi-omv8-install.service || true
    exit 1
fi

tries=0
until wget -q --spider https://github.com; do
    tries=$((tries + 1))
    if [ "$tries" -ge 60 ]; then
        echo "No internet after 10 minutes. Trying again on the next boot."
        exit 1
    fi
    sleep 10
done

export DEBIAN_FRONTEND=noninteractive
if [ ! -e "$state/preinstall-done" ]; then
    apt-get -o DPkg::Lock::Timeout=600 update
    apt-get -o DPkg::Lock::Timeout=600 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold -y upgrade
    wget -O /root/omv-preinstall "$scripts/preinstall"
    bash /root/omv-preinstall
    touch "$state/preinstall-done"
    echo "Pre-install done. Rebooting."
    systemctl reboot
    exit 0
fi

touch "$state/install-started"
wget -O /root/omv-install "$scripts/install"
bash /root/omv-install
SCRIPT
chmod 0755 "$mnt/usr/local/sbin/roobi-omv8-install"

cat > "$mnt/etc/systemd/system/roobi-omv8-install.service" <<'UNIT'
[Unit]
Description=Install OpenMediaVault 8 on first boot (queued by Roobi)
Wants=network-online.target
After=network-online.target armbian-firstrun.service armbian-resize-filesystem.service
ConditionPathExists=!/var/lib/roobi-omv8/done

[Service]
Type=simple
ExecStart=/usr/local/sbin/roobi-omv8-install
TimeoutStartSec=0

[Install]
WantedBy=multi-user.target
UNIT

ln -sf ../roobi-omv8-install.service "$mnt/etc/systemd/system/multi-user.target.wants/roobi-omv8-install.service"
sync
echo "OpenMediaVault 8 will install on first boot (log: /var/log/roobi-omv8-install.log)"
