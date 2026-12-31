#!/bin/bash

# Rust 1.101.0 through rustup. The toolchain argument is the full version.
# A major.minor name is a channel and would follow later point releases.
# The stable channel is not installed. rustup update is not run.
# Docs stay out: the profile is minimal, plus rustfmt and clippy.
# rustup-init 1.29.4 is pinned per architecture. The login user owns
# /opt/rustup and /opt/cargo so that user can run rustup target add.
# Other users can run the compiler. They cannot add a target.

set -euo pipefail

echo "Executing system_add_rust.sh..."

RUST_VERSION="1.101.0"
RUSTC_COMMIT="4fe83d837d4fb63f0c49e9bf5c74ea07cb8ced25"
RUSTUP_VERSION="1.29.4"

case "$(uname -m)" in
  x86_64)
    RUST_TARGET="x86_64-unknown-linux-gnu"
    RUSTUP_INIT_SHA256="dd881cd289f588cae10e098b675fe77e2dc66cba7246a2ef2381f33a0f363c13"
    ;;
  aarch64|arm64)
    RUST_TARGET="aarch64-unknown-linux-gnu"
    RUSTUP_INIT_SHA256="62688ed6e38d7331725d3d7d6029811188350be85d74f07f6edf22929a8a9125"
    ;;
  *)
    echo "ERROR: Unsupported architecture: $(uname -m)"
    exit 1
    ;;
esac

RUSTUP_INIT_URL="https://static.rust-lang.org/rustup/archive/${RUSTUP_VERSION}/${RUST_TARGET}/rustup-init"

if [[ "$(id -u)" -eq 0 ]]; then
  SSH_USER="${SUDO_USER:-}"
else
  SSH_USER="$(id -un)"
fi
if [[ -z "${SSH_USER}" || "${SSH_USER}" == "root" ]]; then
  echo "ERROR: rustup must be owned by the login user"
  exit 1
fi
if ! id -u "${SSH_USER}" >/dev/null 2>&1; then
  echo "ERROR: login user ${SSH_USER} does not exist"
  exit 1
fi

sudo rm -rf /opt/rust /opt/rustup /opt/cargo
sudo install -d -o "${SSH_USER}" -g "${SSH_USER}" -m 0755 /opt/rustup /opt/cargo

# rustup-init decides it is the installer from its own filename. A mktemp
# name makes it look up a proxy called tmp and exit.
tmp="$(mktemp -d)"
init="${tmp}/rustup-init"
curl -fsSL --retry 3 --retry-delay 5 -o "${init}" "${RUSTUP_INIT_URL}"
echo "${RUSTUP_INIT_SHA256}  ${init}" | sha256sum -c -
chmod 0755 "${init}"

sudo -u "${SSH_USER}" -H \
  env RUSTUP_HOME=/opt/rustup CARGO_HOME=/opt/cargo \
  "${init}" -y --no-modify-path \
  --default-toolchain "${RUST_VERSION}" \
  --profile minimal \
  --component rustfmt,clippy
rm -rf "${tmp}"

sudo chown -R "${SSH_USER}:${SSH_USER}" /opt/rustup /opt/cargo
sudo chmod -R u+rwX,go+rX /opt/rustup /opt/cargo

sudo tee /etc/profile.d/rust.sh >/dev/null <<'EOF'
export RUSTUP_HOME=/opt/rustup
export CARGO_HOME=/opt/cargo
export PATH="/opt/cargo/bin:$PATH"
EOF
sudo chmod 0644 /etc/profile.d/rust.sh

as_user() {
  sudo -u "${SSH_USER}" -H env RUSTUP_HOME=/opt/rustup CARGO_HOME=/opt/cargo "$@"
}

installed="$(as_user /opt/cargo/bin/rustc -vV)"
printf '%s\n' "${installed}"
if ! grep -q "rustc ${RUST_VERSION}" <<<"${installed}"; then
  echo "ERROR: rustc version is not ${RUST_VERSION}"
  exit 1
fi
if ! grep -q "commit-hash: ${RUSTC_COMMIT}" <<<"${installed}"; then
  echo "ERROR: rustc commit is not ${RUSTC_COMMIT}"
  exit 1
fi

toolchains="$(as_user /opt/cargo/bin/rustup toolchain list)"
printf '%s\n' "${toolchains}"
if ! grep -q "${RUST_VERSION}" <<<"${toolchains}"; then
  echo "ERROR: toolchain ${RUST_VERSION} is not installed"
  exit 1
fi
if grep -q stable <<<"${toolchains}"; then
  echo "ERROR: the stable channel is installed"
  exit 1
fi

as_user /opt/cargo/bin/rustfmt --version
as_user /opt/cargo/bin/clippy-driver --version

# Prove the login user can add a target, then remove it. The image does
# not keep wasm32-unknown-unknown, llvm-tools, or the Windows target.
as_user /opt/cargo/bin/rustup target add wasm32-unknown-unknown
as_user /opt/cargo/bin/rustup target remove wasm32-unknown-unknown

rustc_path="$(sudo -u "${SSH_USER}" -H bash -lc 'command -v rustc' | tail -n 1 || true)"
rustup_path="$(sudo -u "${SSH_USER}" -H bash -lc 'command -v rustup' | tail -n 1 || true)"
if [[ "${rustc_path}" != "/opt/cargo/bin/rustc" ]]; then
  echo "ERROR: login rustc is ${rustc_path}"
  exit 1
fi
if [[ "${rustup_path}" != "/opt/cargo/bin/rustup" ]]; then
  echo "ERROR: login rustup is ${rustup_path}"
  exit 1
fi

echo "system_add_rust.sh execution completed."
