#!/bin/bash

# Apache Maven 3.10.3 from the archive, ahead of any distro maven on PATH.
# The downloads mirror no longer serves this release. The tarball is a Java
# application, so the same pin is used on every architecture.

set -euo pipefail

echo "Executing system_add_maven.sh..."

MAVEN_VERSION="3.10.3"
MAVEN_SHA512="7d3df2acfb4fd2a6e0e2bd19509e336484cc7c205e6c26bdba4cf5656a6513ee64d97e8de0350eb484b8e905c9b4b0058b9a14086293fed788599b593a3c16ff"
MAVEN_TARBALL="apache-maven-${MAVEN_VERSION}-bin.tar.gz"
wget -nv -O "/tmp/${MAVEN_TARBALL}" "https://archive.apache.org/dist/maven/maven-3/${MAVEN_VERSION}/binaries/${MAVEN_TARBALL}"
echo "${MAVEN_SHA512}  /tmp/${MAVEN_TARBALL}" | sha512sum -c -
sudo rm -rf "/opt/apache-maven-${MAVEN_VERSION}"
sudo tar -xzf "/tmp/${MAVEN_TARBALL}" -C /opt
sudo ln -sfn "/opt/apache-maven-${MAVEN_VERSION}/bin/mvn" /usr/local/bin/mvn
rm -f "/tmp/${MAVEN_TARBALL}"

echo "system_add_maven.sh execution completed."
