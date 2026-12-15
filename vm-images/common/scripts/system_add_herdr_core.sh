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

# A 200 from the URL itself. curl -L is not used, so a redirect cannot
# leave https://releases.herdr.dev/core/.
fetch_release() {
  local url=$1 dest=$2 code
  case "$url" in
    https://releases.herdr.dev/core/*) ;;
    *) echo "ERROR: refusing url outside https://releases.herdr.dev/core/"; exit 1 ;;
  esac
  case "$url" in
    *..*|*'@'*|*' '*|*$'\n'*|*$'\r'*)
      echo "ERROR: refusing url outside https://releases.herdr.dev/core/"
      exit 1
      ;;
  esac
  code=$(curl --proto '=https' --proto-redir '=https' --max-redirs 0 \
    -sS -o "$dest" -w '%{http_code}' "$url") || {
    echo "ERROR: download failed for ${url}"
    exit 1
  }
  if [ "$code" != "200" ]; then
    echo "ERROR: ${url} returned HTTP ${code}"
    exit 1
  fi
}

fetch_release "https://releases.herdr.dev/core/latest.json" "$TMP/manifest.json"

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
fetch_release "$URL" "$TMP/hc.tar.gz"
echo "${WANT}  $TMP/hc.tar.gz" | sha256sum -c -

# The published archive also contains LICENSE and THIRD-PARTY-NOTICES.
# Copy herdr-core's bytes into a new file. A link member is not installed.
if ! python3 - "$TMP/hc.tar.gz" "$TMP/herdr-core" <<'PY'
import sys
import tarfile

archive, dest = sys.argv[1], sys.argv[2]
with tarfile.open(archive, "r:gz") as handle:
    chosen = [
        member for member in handle.getmembers() if member.name == "herdr-core"
    ]
    if len(chosen) != 1:
        sys.exit("ERROR: archive must contain one member named herdr-core")
    member = chosen[0]
    if not member.isreg() or member.issym() or member.islnk():
        sys.exit("ERROR: herdr-core must be a regular file")
    source = handle.extractfile(member)
    if source is None:
        sys.exit("ERROR: archive member herdr-core has no content")
    data = source.read()
if not data:
    sys.exit("ERROR: archive member herdr-core is empty")
with open(dest, "wb") as out:
    out.write(data)
PY
then
  echo "ERROR: failed to unpack herdr-core"
  exit 1
fi

sudo install -m 0755 "$TMP/herdr-core" /usr/local/bin/herdr-core
sudo ln -sfn herdr-core /usr/local/bin/hc

/usr/local/bin/hc --version

echo "system_add_herdr_core.sh execution completed."
