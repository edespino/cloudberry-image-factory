#!/bin/bash

# Install the distro OpenVPN package. Profiles and credentials are not baked.

set -euo pipefail

echo "Executing system_add_openvpn.sh..."

if [[ ! -f /etc/debian_version ]]; then
  echo "ERROR: openvpn provisioner supports Debian and Ubuntu"
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
sudo apt-get update
sudo apt-get install -y openvpn
sudo apt-get clean

if [[ ! -x /usr/sbin/openvpn ]]; then
  echo "ERROR: /usr/sbin/openvpn missing after install"
  exit 1
fi
/usr/sbin/openvpn --version

echo "system_add_openvpn.sh execution completed."
