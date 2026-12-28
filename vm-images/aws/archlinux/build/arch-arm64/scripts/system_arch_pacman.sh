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

# The seed's loader entry has no serial console. EC2 get-console-output
# stays empty until the captured image boots with one.
entry=/boot/loader/entries/arch.conf
if [ -f "${entry}" ] && ! grep -q 'console=ttyS0' "${entry}"; then
  sudo sed -i 's/^options /options console=ttyS0,115200n8 /' "${entry}"
fi

echo "system_arch_pacman.sh execution completed."
