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

echo "system_arch_pacman.sh execution completed."
