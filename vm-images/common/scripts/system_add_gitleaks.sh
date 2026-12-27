#!/bin/bash

# Install gitleaks (secret scanner) system-wide and enable a pre-commit hook
# via /etc/gitconfig's init.templatedir so new clones/inits get it automatically.
# Source: https://github.com/gitleaks/gitleaks

set -euo pipefail

install_git_template() {
  local stock="$1"
  local dest="$2"
  if [[ ! -f "${stock}/info/exclude" || ! -f "${stock}/description" ]]; then
    echo "ERROR: stock git template is incomplete: ${stock}"
    exit 1
  fi
  sudo rm -rf "${dest}"
  sudo mkdir -p "${dest}"
  sudo cp -a "${stock}/." "${dest}/"
  sudo tee "${dest}/hooks/pre-commit" > /dev/null <<'EOF'
#!/bin/bash
# Auto-installed by AMI bake. Bypass with `git commit --no-verify`
# or remove this file from the repo's .git/hooks/.
exec /usr/local/bin/gitleaks protect --staged --redact --verbose
EOF
  sudo chmod 0755 "${dest}/hooks/pre-commit"
  sudo git config --system init.templatedir "${dest}"
}

if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then
  return 0
fi

# A chained image (ubuntu26-gpu) already has the binary. Refresh the
# template and the hook without downloading gitleaks again. The two path
# variables exist so tests can point at a temporary tree.
if [[ "${GITLEAKS_TEMPLATE_ONLY:-}" == "1" ]]; then
  gitleaks_bin="${GITLEAKS_BIN:-/usr/local/bin/gitleaks}"
  if [[ ! -x "${gitleaks_bin}" ]]; then
    echo "ERROR: gitleaks is not installed: ${gitleaks_bin}"
    exit 1
  fi
  install_git_template \
    "${GIT_TEMPLATE_STOCK:-/usr/share/git-core/templates}" \
    "${GIT_TEMPLATE_DEST:-/etc/git-template}"
  exit 0
fi

echo "Executing system_add_gitleaks.sh..."

# Detect architecture (gitleaks uses x64/arm64 naming, not amd64)
case "$(uname -m)" in
  x86_64)        ARCH="x64" ;;
  aarch64|arm64) ARCH="arm64" ;;
  *)             echo "ERROR: Unsupported architecture: $(uname -m)"; exit 1 ;;
esac

# Fetch latest release tag from GitHub
LATEST_TAG=$(curl -fsSL "https://api.github.com/repos/gitleaks/gitleaks/releases/latest" | grep -o '"tag_name": *"[^"]*"' | cut -d'"' -f4)
if [[ -z "${LATEST_TAG}" ]]; then
  echo "ERROR: Failed to determine latest gitleaks release"
  exit 1
fi
VERSION="${LATEST_TAG#v}"
echo "Installing gitleaks ${LATEST_TAG} (linux/${ARCH})"

# Download and extract
TARBALL="gitleaks_${VERSION}_linux_${ARCH}.tar.gz"
DOWNLOAD_URL="https://github.com/gitleaks/gitleaks/releases/download/${LATEST_TAG}/${TARBALL}"
TMP_DIR=$(mktemp -d)

curl -fsSL --retry 3 --retry-delay 5 -o "${TMP_DIR}/${TARBALL}" "${DOWNLOAD_URL}"
tar xzf "${TMP_DIR}/${TARBALL}" -C "${TMP_DIR}"

# Install binary
sudo install -m 0755 "${TMP_DIR}/gitleaks" /usr/local/bin/gitleaks
rm -rf "${TMP_DIR}"

# init.templatedir replaces the default template directory. Copy the distro
# template first, then add the hook, so description, info/exclude, and the
# sample hooks stay.
install_git_template /usr/share/git-core/templates /etc/git-template

# Verify
/usr/local/bin/gitleaks version
echo "init.templatedir = $(sudo git config --system --get init.templatedir)"

echo "system_add_gitleaks.sh execution completed."
