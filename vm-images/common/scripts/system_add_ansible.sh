#!/bin/bash

# Install ansible-core (Rocky AppStream / Ubuntu universe) plus the
# community.sops 2.5.2 collection, unpacked from the GitHub tag into the
# system collection path so all users can use it.
# Sources: Rocky AppStream repo; Ubuntu universe; the community.sops GitHub tag.

set -euo pipefail

echo "Executing system_add_ansible.sh..."

# Detect the operating system
if [ -f /etc/os-release ]; then
    . /etc/os-release
    OS=$ID
else
    echo "Cannot detect operating system"
    exit 1
fi

case "$OS" in
    rocky|rhel|centos|amzn)
        # ansible-core ships in Rocky AppStream — no EPEL needed
        sudo dnf install -y -d0 ansible-core
        ;;
    ubuntu|debian)
        # ansible-core ships in the Ubuntu universe / Debian main archive.
        # --no-install-recommends: ansible-core Recommends the full 'ansible'
        # package, which ships its own community.sops. This script unpacks a
        # pinned tag instead, so that package stays off the image.
        export DEBIAN_FRONTEND=noninteractive
        sudo apt-get update
        sudo apt-get install -y --no-install-recommends ansible-core
        ;;
    *)
        echo "Unsupported operating system: $OS"
        exit 1
        ;;
esac

# community.sops from the GitHub tag. ansible-galaxy asks galaxy.ansible.com
# for API versions before any install, including a git URL, and that call
# fails the bake when Galaxy returns 503. This collection has no dependencies.
# Unpack the tag into the system collection path.
SOPS_VERSION="2.5.2"
SOPS_SHA256="c658a9327e5d41fc9b4e2ef706ff4ac136515f19798b66e8f005358ad20fd4e1"
SOPS_URL="https://github.com/ansible-collections/community.sops/archive/refs/tags/${SOPS_VERSION}.tar.gz"
tmp="$(mktemp -d)"
tarball="${tmp}/community-sops-${SOPS_VERSION}.tar.gz"
curl -fsSL --retry 5 --retry-all-errors --retry-delay 5 -o "${tarball}" "${SOPS_URL}"
echo "${SOPS_SHA256}  ${tarball}" | sha256sum -c -
tar -xzf "${tarball}" -C "${tmp}"
sudo mkdir -p /usr/share/ansible/collections/ansible_collections/community
sudo rm -rf /usr/share/ansible/collections/ansible_collections/community/sops
sudo mv "${tmp}/community.sops-${SOPS_VERSION}" \
  /usr/share/ansible/collections/ansible_collections/community/sops
rm -rf "${tmp}"

# Fail the build if the collection did not land at the system-wide path.
/usr/bin/ansible --version
test -f /usr/share/ansible/collections/ansible_collections/community/sops/galaxy.yml
test -d /usr/share/ansible/collections/ansible_collections/community/sops

echo "system_add_ansible.sh execution completed."
