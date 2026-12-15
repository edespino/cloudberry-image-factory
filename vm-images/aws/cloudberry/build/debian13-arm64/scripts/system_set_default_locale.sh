#!/bin/bash

set -euo pipefail

echo "Executing system_set_default_locale.sh..."

export DEBIAN_FRONTEND=noninteractive

sudo apt-get update
sudo apt-get install -y locales

sudo sed -i 's/^# *\(en_US.UTF-8 UTF-8\)/\1/' /etc/locale.gen
if ! grep -q '^en_US.UTF-8 UTF-8' /etc/locale.gen; then
  echo 'en_US.UTF-8 UTF-8' | sudo tee -a /etc/locale.gen >/dev/null
fi
sudo locale-gen en_US.UTF-8
sudo update-locale LANG=en_US.UTF-8

echo "system_set_default_locale.sh execution completed."
