#!/bin/bash
set -euo pipefail

# ok: the options line has console=ttyS0,115200n8 as its own field.
# missing: that field is absent and no other console= field is present.
# bad: some console= field is not the serial token.
# many: the entry does not have exactly one options line.
classify_loader_console() {
  # systemd-boot strips leading whitespace and still reads the line.
  options_count=$(sudo grep -c '^[[:space:]]*options[[:space:]]' "${entry}" || true)
  if [ "${options_count}" -ne 1 ]; then
    echo many
    return
  fi
  options_line=$(sudo grep '^[[:space:]]*options[[:space:]]' "${entry}" | tr '\t' ' ')
  have_console=0
  bad_console=0
  rest=${options_line}
  while [ -n "${rest}" ]; do
    while [ "${rest# }" != "${rest}" ]; do
      rest=${rest# }
    done
    if [ -z "${rest}" ]; then
      break
    fi
    token=${rest%% *}
    case "${token}" in
      console=ttyS0,115200n8)
        have_console=1
        ;;
      console=*)
        bad_console=1
        ;;
    esac
    case "${rest}" in
      *" "*) rest=${rest#* } ;;
      *) rest= ;;
    esac
  done
  if [ "${bad_console}" -eq 1 ]; then
    echo bad
    return
  fi
  if [ "${have_console}" -eq 1 ]; then
    echo ok
    return
  fi
  echo missing
}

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
# The console value has to be its own field on the one options line.
# A copy anywhere else in the file is not that field.
entry="${ARCH_LOADER_ENTRY:-/boot/loader/entries/arch.conf}"
if ! sudo test -f "${entry}"; then
  echo "boot entry missing: ${entry}"
  exit 1
fi
case "$(classify_loader_console)" in
  ok)
    ;;
  missing)
    sudo sed -i 's/^[[:space:]]*options[[:space:]]/options console=ttyS0,115200n8 /' "${entry}"
    ;;
  bad)
    echo "serial console token is not console=ttyS0,115200n8 in ${entry}"
    sudo grep '^[[:space:]]*options[[:space:]]' "${entry}" || true
    exit 1
    ;;
  *)
    echo "expected one options line in ${entry}"
    exit 1
    ;;
esac
if [ "$(classify_loader_console)" != ok ]; then
  echo "serial console was not added to ${entry}"
  sudo grep '^[[:space:]]*options[[:space:]]' "${entry}" || true
  exit 1
fi
sudo grep '^[[:space:]]*options[[:space:]]' "${entry}"
# The capture wipe clears the machine id. Mask the wizard or the test
# instance stops at the serial prompt and Session Manager never sees it.
sudo systemctl mask systemd-firstboot.service

echo "system_arch_pacman.sh execution completed."
