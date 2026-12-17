#!/bin/bash

# Enable strict mode for better error handling
set -euo pipefail

echo "Executing system_add_cbdb_build_deb_dependencies.sh..."

export DEBIAN_FRONTEND=noninteractive

sudo apt-get update
sudo apt-get upgrade -y

# Debian's bat package installs batcat. The image command is bat.
sudo apt-get install -y \
    autoconf \
    automake \
    bison \
    build-essential \
    ca-certificates \
    cmake \
    curl \
    flex \
    g++ \
    gcc \
    git \
    patch \
    gnupg \
    htop \
    libapr1-dev \
    libaprutil1-dev \
    libbz2-dev \
    libcurl4-openssl-dev \
    libevent-dev \
    libffi-dev \
    libicu-dev \
    libipc-run-perl \
    libkrb5-dev \
    libldap2-dev \
    liblz4-dev \
    libpam0g-dev \
    libperl-dev \
    libprotobuf-c-dev \
    libprotobuf-dev \
    libreadline-dev \
    libssl-dev \
    libtest-simple-perl \
    libtool \
    liburing-dev \
    libuv1-dev \
    libxml2-dev \
    libyaml-dev \
    libzstd-dev \
    lsof \
    m4 \
    make \
    maven \
    meson \
    ninja-build \
    openjdk-21-jdk \
    openssh-server \
    openssl \
    pkg-config \
    protobuf-c-compiler \
    protobuf-compiler \
    python3 \
    python3-dev \
    python3-pip \
    python3-psutil \
    python3-setuptools \
    python3-venv \
    python3-yaml \
    ripgrep \
    rsync \
    time \
    tmux \
    tree \
    unzip \
    uuid-dev \
    vim \
    wget \
    zlib1g-dev \
    bat

if [ -x /usr/bin/batcat ] && [ ! -e /usr/bin/bat ]; then
    sudo ln -sf /usr/bin/batcat /usr/bin/bat
fi

sudo apt-get clean

echo "system_add_cbdb_build_deb_dependencies.sh execution completed."
