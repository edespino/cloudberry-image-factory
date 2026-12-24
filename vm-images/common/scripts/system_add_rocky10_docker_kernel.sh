#!/bin/bash

# Docker on Rocky 10 needs xt_addrtype and br_netfilter from
# kernel-modules-extra. The base AMI kernel can be ahead of the modules
# package in the repos. This is the SynxDB Cloud Rocky 10 mechanism:
# upgrade kernel-core to the repo version, install modules-extra for that
# package, then reboot before system_add_docker.sh runs.

set -euo pipefail

echo "Executing system_add_rocky10_docker_kernel.sh..."

sudo dnf update -y -d0 kernel-core
NEW_KERNEL=$(rpm -q --queryformat '%{VERSION}-%{RELEASE}.%{ARCH}\n' kernel-core | sort -V | tail -1)
echo "Installing kernel-modules-extra for kernel ${NEW_KERNEL}"
sudo dnf install -y -d0 "kernel-modules-extra-${NEW_KERNEL}"

echo "system_add_rocky10_docker_kernel.sh execution completed."
