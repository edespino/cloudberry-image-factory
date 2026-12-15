#!/bin/bash

# Install GitLab CLI (glab) 1.140.0 from the official GitLab release.
# The Ubuntu archive package is older. Do not install that package.
# One script serves both architectures: the deb name follows dpkg.
# checksums.txt is downloaded at install time and is not a stored pin.

set -euo pipefail

echo "Executing system_add_glab.sh..."

GLAB_VERSION="1.140.0"
case "$(dpkg --print-architecture)" in
  amd64)
    DEB="glab_${GLAB_VERSION}_linux_amd64.deb"
    ;;
  arm64)
    DEB="glab_${GLAB_VERSION}_linux_arm64.deb"
    ;;
  *)
    echo "ERROR: unsupported dpkg architecture: $(dpkg --print-architecture)"
    exit 1
    ;;
esac

BASE_URL="https://gitlab.com/gitlab-org/cli/-/releases/v${GLAB_VERSION}/downloads"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

echo "Installing glab ${GLAB_VERSION} from ${DEB}"

curl -fsSL --retry 3 --retry-delay 5 -o "${TMP_DIR}/${DEB}" "${BASE_URL}/${DEB}"
curl -fsSL --retry 3 --retry-delay 5 -o "${TMP_DIR}/checksums.txt" "${BASE_URL}/checksums.txt"

awk -v deb="${DEB}" '$2 == deb && $1 ~ /^[0-9a-f]{64}$/ { print $1 "  " $2 }' \
  "${TMP_DIR}/checksums.txt" > "${TMP_DIR}/want.txt"
if [[ "$(wc -l < "${TMP_DIR}/want.txt" | tr -d '[:space:]')" -ne 1 ]]; then
  echo "ERROR: checksums.txt has no single sha256 entry for ${DEB}"
  exit 1
fi
(
  cd "${TMP_DIR}"
  sha256sum -c want.txt
)

export DEBIAN_FRONTEND=noninteractive
sudo apt-get update
sudo apt-get install -y "${TMP_DIR}/${DEB}"
# Keep the release build if a later apt run sees the older archive package.
sudo apt-mark hold glab
sudo apt-get clean

if [[ ! -x /usr/bin/glab ]]; then
  echo "ERROR: /usr/bin/glab missing after install"
  exit 1
fi
ver="$(/usr/bin/glab version)"
printf '%s\n' "${ver}"
if [[ "${ver}" != *"${GLAB_VERSION}"* ]]; then
  echo "ERROR: glab version is not ${GLAB_VERSION}"
  exit 1
fi

echo "system_add_glab.sh execution completed."
