#!/bin/bash
set -euo pipefail

echo "Executing system_arch_pacman.sh..."

case "$(uname -m)" in
  x86_64)
    keyring=archlinux
    hold=""
    ;;
  aarch64|arm64)
    keyring=archlinuxarm
    # The seed built ena for this linux-aarch64 release. A full upgrade
    # replaces /boot/Image with a kernel that has no ena module.
    hold=linux-aarch64
    ;;
  *)
    echo "ERROR: Unsupported architecture: $(uname -m)"
    exit 1
    ;;
esac

sudo pacman-key --init
sudo pacman-key --populate "${keyring}"
if [ -n "${hold}" ]; then
  sudo pacman -Syu --noconfirm --ignore "${hold}"
  # depmod writes modules.dep. The package owns the module files under
  # the release directory, not that generated file.
  kver=""
  while IFS= read -r listed; do
    case "${listed}" in
      /usr/lib/modules/*/*|/lib/modules/*/*)
        one=${listed#/usr/lib/modules/}
        one=${one#/lib/modules/}
        one=${one%%/*}
        if [ -z "${one}" ]; then
          continue
        fi
        if [ -n "${kver}" ] && [ "${kver}" != "${one}" ]; then
          echo "more than one linux-aarch64 module tree" >&2
          exit 1
        fi
        kver=${one}
        ;;
    esac
  done < <(sudo pacman -Qlq "${hold}")
  if [ -z "${kver}" ]; then
    echo "linux-aarch64 module tree missing" >&2
    exit 1
  fi
  if ! sudo modinfo -k "${kver}" ena >/dev/null; then
    echo "ena missing for boot kernel ${kver}" >&2
    exit 1
  fi
else
  sudo pacman -Syu --noconfirm
fi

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
