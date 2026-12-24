#!/bin/bash

# Apache Maven 3.10.0 from the archive, ahead of any distro maven on PATH.
# The downloads mirror no longer serves 3.10.0. The tarball is a Java
# application, so the same pin is used on every architecture.

set -euo pipefail

echo "Executing system_add_maven.sh..."

MAVEN_VERSION="3.10.0"
MAVEN_SHA512="908b1501bfb420bf7c8affb855534a9c407fd6099367bfb9f2f2dcb8e9799102bffb84518cde74c679bd76870247c6528683abdd620581bffa90f95d92d175aa"
MAVEN_TARBALL="apache-maven-${MAVEN_VERSION}-bin.tar.gz"
wget -nv -O "/tmp/${MAVEN_TARBALL}" "https://archive.apache.org/dist/maven/maven-3/${MAVEN_VERSION}/binaries/${MAVEN_TARBALL}"
echo "${MAVEN_SHA512}  /tmp/${MAVEN_TARBALL}" | sha512sum -c -
sudo rm -rf "/opt/apache-maven-${MAVEN_VERSION}"
sudo tar -xzf "/tmp/${MAVEN_TARBALL}" -C /opt
sudo ln -sfn "/opt/apache-maven-${MAVEN_VERSION}/bin/mvn" /usr/local/bin/mvn
rm -f "/tmp/${MAVEN_TARBALL}"

echo "system_add_maven.sh execution completed."
