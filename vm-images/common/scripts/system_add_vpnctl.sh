#!/bin/bash

# Install vpnctl. Vault pointers, the account file, and VPN material
# are host files supplied when the image is used. This script does not
# create them.

set -euo pipefail

echo "Executing system_add_vpnctl.sh..."

WRAPPER_SRC="/tmp/vpnctl"
INNER_SRC="/tmp/vpnctl-inner.sh"
[[ -f "${WRAPPER_SRC}" ]] || { echo "ERROR: ${WRAPPER_SRC} was not uploaded"; exit 1; }
[[ -f "${INNER_SRC}" ]] || { echo "ERROR: ${INNER_SRC} was not uploaded"; exit 1; }

sudo install -m 0755 "${WRAPPER_SRC}" /usr/local/bin/vpnctl
sudo install -m 0755 "${INNER_SRC}" /usr/local/bin/vpnctl-inner.sh
rm -f "${WRAPPER_SRC}" "${INNER_SRC}"

if [[ -e /home/ubuntu/.config/vpnctl/op-vpn.env \
   || -e /home/ubuntu/.config/vpnctl/op-account \
   || -e /home/ubuntu/.config/vpnctl/gitlab-known-host ]]; then
  echo "ERROR: vpn pointer files must not be baked into the image"
  exit 1
fi

found="$(sudo -n -u ubuntu env -i HOME=/home/ubuntu bash --noprofile --norc -c 'command -v vpnctl')"
[[ "${found}" == "/usr/local/bin/vpnctl" ]] || {
  echo "ERROR: vpnctl is not on the non-login PATH (${found})"
  exit 1
}

echo "system_add_vpnctl.sh execution completed."
