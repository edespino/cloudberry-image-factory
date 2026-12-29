#!/bin/bash

# en_US.UTF-8 for the Cloudberry build. Arch locale-gen reads /etc/locale.gen
# and takes no locale argument. The systemd locale file is /etc/locale.conf.
# update-locale is a Debian command and is not on this image.

set -euo pipefail

echo "Executing system_set_default_locale.sh..."

sudo sed -i 's/^#[[:space:]]*\(en_US.UTF-8 UTF-8\)/\1/' /etc/locale.gen
if ! grep -q '^en_US.UTF-8 UTF-8' /etc/locale.gen; then
    echo 'en_US.UTF-8 UTF-8' | sudo tee -a /etc/locale.gen >/dev/null
fi
sudo locale-gen
echo 'LANG=en_US.UTF-8' | sudo tee /etc/locale.conf >/dev/null

echo "system_set_default_locale.sh execution completed."
