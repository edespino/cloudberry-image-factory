#!/bin/bash

# Install herdr-core (hc) system-wide.
# Source: https://releases.herdr.dev/core/install.sh
# Latest release at build time. The manifest publishes sha256. Nothing pinned.
#
# Versioning policy: latest upstream release at build time, nothing pinned.
# Tradeoff: the image is not byte-reproducible across build days. The
# resolved version and `hc --version` output are logged below so the baked
# version is recoverable from the build output. Platform goss tests assert
# the version command runs.
#
# The binary is installed for every user at /usr/local/bin. The official
# installer writes $HOME/.local/bin, which is /root/.local/bin when Packer
# runs as root and is not on ubuntu's PATH.

set -euo pipefail

echo "Executing system_add_herdr_core.sh..."

case "$(uname -m)" in
  x86_64)        ARCH="x86_64" ;;
  aarch64|arm64) ARCH="aarch64" ;;
  *)             echo "ERROR: Unsupported architecture: $(uname -m)"; exit 1 ;;
esac

TARGET="linux-${ARCH}"
echo "Detected architecture: ${ARCH} (target ${TARGET})"

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

curl -fsSL "https://releases.herdr.dev/core/latest.json" -o "$TMP/manifest.json"

if ! python3 - "$TMP/manifest.json" "$TARGET" >"$TMP/fields" <<'PY'
import json
import re
import sys

path, target = sys.argv[1], sys.argv[2]
with open(path, encoding="utf-8") as handle:
    doc = json.load(handle)

version = doc.get("version")
entry = (doc.get("targets") or {}).get(target)
if not isinstance(version, str) or not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._+-]*", version):
    sys.exit("ERROR: manifest version is missing or not a token")
if not isinstance(entry, dict):
    sys.exit("ERROR: manifest has no target %s" % target)

url = entry.get("url")
digest = entry.get("sha256")
url_ok = isinstance(url, str) and re.fullmatch(
    r"https://releases\.herdr\.dev/core/[A-Za-z0-9._~/-]+", url
)
if not url_ok or ".." in url or "@" in url:
    sys.exit("ERROR: manifest url is outside https://releases.herdr.dev/core/")
if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
    sys.exit("ERROR: manifest sha256 is not 64 hex characters")

print(version)
print(url)
print(digest)
PY
then
  echo "ERROR: failed to parse https://releases.herdr.dev/core/latest.json"
  exit 1
fi

mapfile -t FIELDS < "$TMP/fields"
if [ "${#FIELDS[@]}" -ne 3 ]; then
  echo "ERROR: manifest parse did not return version, url, and sha256"
  exit 1
fi

VERSION="${FIELDS[0]}"
URL="${FIELDS[1]}"
WANT="${FIELDS[2]}"

case "$URL" in
  https://releases.herdr.dev/core/*) ;;
  *) echo "ERROR: refusing url outside https://releases.herdr.dev/core/"; exit 1 ;;
esac
case "$URL" in
  *..*|*'@'*|*' '*|*$'\n'*|*$'\r'*)
    echo "ERROR: refusing url outside https://releases.herdr.dev/core/"
    exit 1
    ;;
esac
if [[ ! "$WANT" =~ ^[0-9a-f]{64}$ ]]; then
  echo "ERROR: sha256 is not 64 hex characters"
  exit 1
fi

echo "herdr-core version: ${VERSION}"
echo "Downloading: ${URL}"
curl -fsSL -o "$TMP/hc.tar.gz" "$URL"
echo "${WANT}  $TMP/hc.tar.gz" | sha256sum -c -

# The published archive has a top-level member named herdr-core.
tar -xzf "$TMP/hc.tar.gz" -C "$TMP" herdr-core
if [ ! -f "$TMP/herdr-core" ] || [ -L "$TMP/herdr-core" ]; then
  echo "ERROR: archive member herdr-core is not a regular file"
  exit 1
fi

sudo install -m 0755 "$TMP/herdr-core" /usr/local/bin/herdr-core
sudo ln -sfn herdr-core /usr/local/bin/hc

/usr/local/bin/hc --version

echo "system_add_herdr_core.sh execution completed."
