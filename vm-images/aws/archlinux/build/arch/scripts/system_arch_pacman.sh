#!/bin/bash
set -euo pipefail

echo "Executing system_arch_pacman.sh..."

case "$(uname -m)" in
  x86_64)
    keyring=archlinux
    ;;
  aarch64|arm64)
    keyring=archlinuxarm
    ;;
  *)
    echo "ERROR: Unsupported architecture: $(uname -m)"
    exit 1
    ;;
esac

sudo pacman-key --init
sudo pacman-key --populate "${keyring}"
sudo pacman -Syu --noconfirm

# The ESP is mounted at /boot with umask 0077. The build user cannot see
# the loader entry, and a skipped edit leaves get-console-output empty.
entry=/boot/loader/entries/arch.conf
if ! sudo test -f "${entry}"; then
  echo "boot entry missing: ${entry}"
  exit 1
fi
if ! sudo grep -q 'console=ttyS0' "${entry}"; then
  sudo sed -i 's/^options /options console=ttyS0,115200n8 /' "${entry}"
fi
if ! sudo grep -q 'console=ttyS0,115200n8' "${entry}"; then
  echo "serial console was not added to ${entry}"
  sudo grep '^options ' "${entry}" || true
  exit 1
fi
sudo grep '^options ' "${entry}"
# The capture wipe clears the machine id. Mask the wizard or the test
# instance stops at the serial prompt and Session Manager never sees it.
sudo systemctl mask systemd-firstboot.service

echo "system_arch_pacman.sh execution completed."
