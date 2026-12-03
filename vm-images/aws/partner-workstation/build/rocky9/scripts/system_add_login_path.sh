#!/bin/bash

# sudo -i sets secure_path and omits /usr/local/bin. A rocky login then
# cannot find kubectl, k9s, helm, or omnistrate-ctl. Login shells source this.

set -euo pipefail

echo "Executing system_add_login_path.sh..."

sudo tee /etc/profile.d/00-usr-local-bin.sh >/dev/null <<'EOF'
case ":${PATH}:" in
  *:/usr/local/bin:*) ;;
  *) PATH="/usr/local/bin:${PATH}" ;;
esac
export PATH
EOF
sudo chmod 644 /etc/profile.d/00-usr-local-bin.sh

echo "system_add_login_path.sh execution completed."
