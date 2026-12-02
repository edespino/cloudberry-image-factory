#!/bin/bash

# Packages for the partner workstation. No compilers, no Java, no Go, no Maven.
# EPEL is enabled only for the_silver_searcher and bat.

set -euo pipefail

echo "Executing system_add_partner_workstation_dependencies.sh..."

sudo dnf makecache
sudo dnf install -y -d0 epel-release
sudo rpm --import https://dl.fedoraproject.org/pub/epel/RPM-GPG-KEY-EPEL-9
sudo rpm --import https://dl.rockylinux.org/pub/sig/9/cloud/x86_64/cloud-kernel/RPM-GPG-KEY-Rocky-SIG-Cloud
sudo dnf makecache
sudo dnf config-manager --disable epel

sudo dnf install -y -d0 \
  git \
  vim \
  tmux \
  wget \
  curl \
  unzip \
  less \
  bind-utils \
  lsof \
  nc \
  rsync \
  tree \
  jq

sudo dnf install -y -d0 --enablerepo=epel the_silver_searcher bat

sudo dnf clean all

echo "system_add_partner_workstation_dependencies.sh execution completed."
