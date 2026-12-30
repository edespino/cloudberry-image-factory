#!/bin/bash

# Cloudberry build packages for Arch. Names are packages in core or extra on
# official x86_64 and on Arch Linux ARM aarch64. Debian -dev splits are one
# package here. g++ is /usr/bin/g++ from gcc. Test::Simple is inside perl
# (the perl package provides perl-test-simple). uuid headers ship in
# util-linux-libs, which the base util-linux package already depends on.
# jdk21-openjdk is in this transaction so maven's java-environment dependency
# cannot select a different JDK. inetutils provides /usr/bin/hostname.
# Arch base does not.

set -euo pipefail

echo "Executing system_add_cbdb_build_pacman_dependencies.sh..."

sudo pacman -S --noconfirm --needed \
    autoconf \
    automake \
    apr \
    apr-util \
    base-devel \
    bat \
    bison \
    bzip2 \
    ca-certificates \
    cmake \
    curl \
    flex \
    gcc \
    git \
    gnupg \
    htop \
    icu \
    inetutils \
    jdk21-openjdk \
    krb5 \
    libevent \
    libffi \
    libldap \
    libtool \
    liburing \
    libuv \
    libxml2 \
    libyaml \
    lsof \
    lz4 \
    m4 \
    make \
    maven \
    meson \
    ninja \
    openssh \
    openssl \
    pam \
    patch \
    perl \
    perl-ipc-run \
    pkgconf \
    protobuf \
    protobuf-c \
    python \
    python-pip \
    python-psutil \
    python-setuptools \
    python-yaml \
    readline \
    ripgrep \
    rsync \
    time \
    tmux \
    tree \
    unzip \
    vim \
    wget \
    xz \
    zlib \
    zstd

if [[ ! -x /usr/lib/jvm/java-21-openjdk/bin/java ]]; then
    echo "jdk21-openjdk did not install /usr/lib/jvm/java-21-openjdk/bin/java"
    exit 1
fi
sudo archlinux-java set java-21-openjdk
java -version

echo "system_add_cbdb_build_pacman_dependencies.sh execution completed."
