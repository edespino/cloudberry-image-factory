#!/bin/bash

# Point java and JAVA_HOME at OpenJDK 21.
# Rocky keeps Java 8 and 11 beside 21, so the Rocky path is selected
# explicitly and alternatives is set to it. Arch's jdk21-openjdk installs
# that same path and has no alternatives binary, so it uses java on PATH.
# Debian and Ubuntu install only 21, and that package already owns /usr/bin/java.

set -euo pipefail

echo "Executing system_config_java21_home.sh..."

ROCKY_JAVA="/usr/lib/jvm/java-21-openjdk/bin/java"
if [[ -x "$ROCKY_JAVA" && ( -x /usr/sbin/alternatives || -x /usr/bin/alternatives ) ]]; then
  JAVA_BIN=$(readlink -f "$ROCKY_JAVA")
  sudo alternatives --install /usr/bin/java java "$JAVA_BIN" 2100000
  sudo alternatives --set java "$JAVA_BIN"
else
  JAVA_BIN=$(readlink -f "$(command -v java)")
fi

if [[ ! -x "$JAVA_BIN" ]]; then
  echo "Java 21 binary not found or not executable"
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
