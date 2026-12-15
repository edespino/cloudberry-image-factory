#!/bin/bash

# Debian's OpenJDK 21 package sets /usr/bin/java. Record that home for
# login shells. Rocky 10's copy of this script uses a different path.

set -euo pipefail

echo "Executing system_config_java21_home.sh..."

JAVA_BIN=$(readlink -f "$(command -v java)")
if [[ ! -x "$JAVA_BIN" ]]; then
  echo "Java binary not found or not executable"
  exit 1
fi
JAVA_HOME=$(dirname "$(dirname "$JAVA_BIN")")

sudo tee /etc/profile.d/java.sh >/dev/null <<EOF
export JAVA_HOME=${JAVA_HOME}
export PATH=\$JAVA_HOME/bin:\$PATH
EOF
sudo chmod 644 /etc/profile.d/java.sh

java -version
echo "system_config_java21_home.sh execution completed."
