#!/bin/bash

# Rust 1.101.0, the stable release on 2026-12-24. The pieces are the
# upstream rustc, standard library, cargo, rustfmt, and clippy archives.
# The combined rust archive is larger than the pin checker allows and it
# includes rust-docs, which these images do not install.

set -euo pipefail

echo "Executing system_add_rust.sh..."

RUST_VERSION="1.101.0"
case "$(uname -m)" in
  x86_64)
    RUST_TARGET="x86_64-unknown-linux-gnu"
    RUSTC_SHA256="e4b015cbd2cc8abd44ab79e97f813e9f6053069ef1cb3093829d2f25e1a6baed"
    CARGO_SHA256="3e345d27736d3fd84da125f6d9023c493bceaa3a8a6d5007cb3988a28fbca20e"
    RUST_STD_SHA256="6114df92459b012144a6cdefd7779549344a115cb145d55541a51cba7719b3b4"
    RUSTFMT_SHA256="e7e9e6336f64abfb6931ebf86fe53f0f5a335d9f839b7e0f8e0a50ad2ea98e05"
    CLIPPY_SHA256="f5c4516c2e69d95a10ee2103d723470654b9b8ab17c499827736df52299ea40f"
    ;;
  aarch64|arm64)
    RUST_TARGET="aarch64-unknown-linux-gnu"
    RUSTC_SHA256="accc191a7172350b5e14938f3469e56eabd61be07633546dbd7d8191d226a16a"
    CARGO_SHA256="4fcfeadf7d1bf075a53fc34f2aa9bbecb8e31eb67b94703238b7c74ce6583dd8"
    RUST_STD_SHA256="dab6c2ead08407a4c2ab2b28939811caa30d52d5119ef514f38cbef621748926"
    RUSTFMT_SHA256="81b1c4cf297b644533b65293958893f240c77a68c283f4cee33380ef9c7a7a1e"
    CLIPPY_SHA256="e52f6b3b312c23a1fad7f714aa98fc3b3622347c484f0036fe93d513adf6ed2a"
    ;;
  *)
    echo "ERROR: Unsupported architecture: $(uname -m)"
    exit 1
    ;;
esac

RUSTC_TARBALL="rustc-${RUST_VERSION}-${RUST_TARGET}.tar.xz"
CARGO_TARBALL="cargo-${RUST_VERSION}-${RUST_TARGET}.tar.xz"
RUST_STD_TARBALL="rust-std-${RUST_VERSION}-${RUST_TARGET}.tar.xz"
RUSTFMT_TARBALL="rustfmt-${RUST_VERSION}-${RUST_TARGET}.tar.xz"
CLIPPY_TARBALL="clippy-${RUST_VERSION}-${RUST_TARGET}.tar.xz"

RUSTC_URL="https://static.rust-lang.org/dist/${RUSTC_TARBALL}"
CARGO_URL="https://static.rust-lang.org/dist/${CARGO_TARBALL}"
RUST_STD_URL="https://static.rust-lang.org/dist/${RUST_STD_TARBALL}"
RUSTFMT_URL="https://static.rust-lang.org/dist/${RUSTFMT_TARBALL}"
CLIPPY_URL="https://static.rust-lang.org/dist/${CLIPPY_TARBALL}"

if ! command -v xz >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update -y
    sudo apt-get install -y xz-utils
  elif command -v dnf >/dev/null 2>&1; then
    sudo dnf install -y -d0 xz
  else
    echo "ERROR: xz is required to unpack the Rust toolchain"
    exit 1
  fi
fi

install_pinned() {
  local name="$1"
  local url="$2"
  local sha="$3"
  local tarball dir
  tarball="$(basename "$url")"
  wget -nv -O "/tmp/${tarball}" "$url"
  echo "${sha}  /tmp/${tarball}" | sha256sum -c -
  rm -rf "/tmp/${name}"
  mkdir -p "/tmp/${name}"
  tar -xJf "/tmp/${tarball}" -C "/tmp/${name}"
  dir="$(find "/tmp/${name}" -mindepth 1 -maxdepth 1 -type d)"
  sudo "${dir}/install.sh" --prefix=/opt/rust
  rm -rf "/tmp/${name}" "/tmp/${tarball}"
}

install_pinned rustc "$RUSTC_URL" "$RUSTC_SHA256"
install_pinned rust-std "$RUST_STD_URL" "$RUST_STD_SHA256"
install_pinned cargo "$CARGO_URL" "$CARGO_SHA256"
install_pinned rustfmt "$RUSTFMT_URL" "$RUSTFMT_SHA256"
install_pinned clippy "$CLIPPY_URL" "$CLIPPY_SHA256"

echo 'export PATH=$PATH:/opt/rust/bin' | sudo tee /etc/profile.d/rust.sh >/dev/null

/opt/rust/bin/rustc --version
/opt/rust/bin/cargo --version
/opt/rust/bin/rustfmt --version
/opt/rust/bin/clippy-driver --version

echo "system_add_rust.sh execution completed."
