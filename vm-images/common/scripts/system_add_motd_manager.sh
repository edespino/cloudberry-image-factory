#!/bin/bash

# Enable strict mode for better error handling
set -euo pipefail

# Header indicating the script execution
echo "Executing system_add_motd_manager.sh..."

# Login banner is the Synx mark. An unset or other value still selects it.
MOTD_TEMPLATE="${MOTD_TEMPLATE:-synx}"
if [[ "$MOTD_TEMPLATE" != "synx" ]]; then
  echo "MOTD_TEMPLATE='$MOTD_TEMPLATE' is not used. Login banner is synx."
  MOTD_TEMPLATE=synx
fi

echo "Using MOTD template: $MOTD_TEMPLATE"

# Create template storage directory
sudo mkdir -p /usr/local/share/motd-templates

# Install Synx template
cat <<'EOF' | sudo tee /usr/local/share/motd-templates/synx.txt >/dev/null

    ███████████░  █               █        ███████        █               █
  ▓█              ▓█              █     ██         ██     █              █░
  █                █▒            █     █             █    ░█            ▓█
  ░█                ░█░        ██     █░             ░█     ██        ▒█
    ▒████████          ░██████        █               █        ██████░
             ░█           █           █               █     ██        ▒█
              █░          █           █               █    █            ▓█
              █           █           █               █   █              █░
  ███████████▒            █           █               █   █               █

EOF

sudo chmod 644 /usr/local/share/motd-templates/*.txt

# Create configuration file with selected template
cat <<EOF | sudo tee /etc/motd.conf >/dev/null
# MOTD Manager Configuration
MOTD_TEMPLATE=${MOTD_TEMPLATE}
EOF

sudo chmod 644 /etc/motd.conf

# Install the main MOTD manager script
cat <<'EOF' | sudo tee /usr/local/sbin/motd-manager >/dev/null
#!/usr/bin/env bash

# MOTD Manager - Template-based dynamic MOTD generator
set -euo pipefail

# Load configuration
MOTD_TEMPLATE="synx"
if [[ -f /etc/motd.conf ]]; then
  source /etc/motd.conf
fi

# Helper functions
hr1() { printf '%*s\n' "${COLUMNS:-80}" '' | tr ' ' '='; }
hr() { printf '%*s\n' "${COLUMNS:-80}" '' | tr ' ' '-'; }

# Gather system information
HOST="$(hostname -f 2>/dev/null || hostname)"
OS="$(. /etc/os-release; echo "$PRETTY_NAME")"
KERNEL="$(uname -r)"
UPTIME="$(uptime -p | sed 's/^up //')"
LOAD="$(cut -d' ' -f1-3 </proc/loadavg)"
MEM="$(free -h | awk '/Mem:/ {print $3 "/" $2 " used"}')"
DISK="$(df -h --output=used,size,pcent,target -x tmpfs -x devtmpfs | \
  awk 'NR>1 && $4=="/" {printf "%s/%s (%s)", $1, $2, $3}')"
IPV4="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
if [[ -z "${IPV4}" ]]; then
  # inetutils hostname has no -I. Read the address from the interface.
  IPV4="$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4; exit}' | cut -d/ -f1 || true)"
fi
SESTATE="$(getenforce 2>/dev/null || echo N/A)"

# OS-aware package counting
if command -v rpm >/dev/null 2>&1; then
    PKGCOUNT="$(rpm -qa | wc -l)"
    PKGTYPE="RPMs"
elif command -v dpkg >/dev/null 2>&1; then
    PKGCOUNT="$(dpkg -l | grep -c '^ii')"
    PKGTYPE="DEBs"
elif command -v pacman >/dev/null 2>&1; then
    PKGCOUNT="$(pacman -Qq | wc -l | tr -d ' ')"
    PKGTYPE="Pkgs"
else
    PKGCOUNT="N/A"
    PKGTYPE="Pkgs"
fi

# Load and display template
TEMPLATE_FILE="/usr/local/share/motd-templates/${MOTD_TEMPLATE}.txt"
if [[ ! -f "$TEMPLATE_FILE" ]]; then
  echo "Error: Template '$MOTD_TEMPLATE' not found at $TEMPLATE_FILE" >&2
  echo "Available templates:" >&2
  ls -1 /usr/local/share/motd-templates/*.txt 2>/dev/null | xargs -n1 basename | sed 's/.txt$//' >&2
  exit 1
fi

hr1
cat "$TEMPLATE_FILE"
hr
echo "  Host:        $HOST"
echo "  OS:          $OS"
echo "  Kernel:      $KERNEL"
echo "  Uptime:      $UPTIME"
echo "  Load:        $LOAD"
echo "  Memory:      $MEM"
echo "  Root FS:     $DISK"
echo "  IPv4:        ${IPV4:-N/A}"
echo "  SELinux:     $SESTATE"
echo "  $PKGTYPE:        $PKGCOUNT"
hr

echo "  Docs: https://www.synxdata.com/  |  User: ${USER}"
hr1
EOF

sudo chmod +x /usr/local/sbin/motd-manager

# Install the template switcher utility
cat <<'EOF' | sudo tee /usr/local/bin/motd-switch >/dev/null
#!/usr/bin/env bash

# MOTD Template Switcher
set -euo pipefail

TEMPLATE_DIR="/usr/local/share/motd-templates"
CONFIG_FILE="/etc/motd.conf"

show_help() {
  cat <<HELP
Usage: motd-switch [TEMPLATE]

Switch the MOTD template used at login.

Available templates:
$(ls -1 "$TEMPLATE_DIR"/*.txt 2>/dev/null | xargs -n1 basename | sed 's/.txt$/  - /')

Examples:
  motd-switch synx          Switch to the Synx MOTD
  motd-switch --help        Show this help message

Current template:
$(grep MOTD_TEMPLATE "$CONFIG_FILE" 2>/dev/null || echo "  Not configured")

To see the new MOTD immediately, run: /usr/local/sbin/motd-manager
HELP
}

if [[ $# -eq 0 ]] || [[ "$1" == "--help" ]] || [[ "$1" == "-h" ]]; then
  show_help
  exit 0
fi

TEMPLATE="$1"
TEMPLATE_FILE="$TEMPLATE_DIR/${TEMPLATE}.txt"

if [[ ! -f "$TEMPLATE_FILE" ]]; then
  echo "Error: Template '$TEMPLATE' not found" >&2
  echo "" >&2
  show_help
  exit 1
fi

# Update configuration
sudo sed -i "s/^MOTD_TEMPLATE=.*/MOTD_TEMPLATE=$TEMPLATE/" "$CONFIG_FILE"

echo "✓ MOTD template switched to: $TEMPLATE"
echo ""
echo "Preview (will show at next login):"
echo ""
/usr/local/sbin/motd-manager
EOF

sudo chmod +x /usr/local/bin/motd-switch

# Add profile.d hook for interactive shells
cat <<'EOF' | sudo tee /etc/profile.d/10-motd.sh >/dev/null
# Show dynamic MOTD for interactive logins
[ -t 1 ] && /usr/local/sbin/motd-manager
EOF

sudo chmod 644 /etc/profile.d/10-motd.sh

# Footer indicating the script execution is complete
echo "system_add_motd_manager.sh execution completed."
echo "  - Templates available: synx"
echo "  - Selected template: ${MOTD_TEMPLATE}"
echo "  - Switch command: motd-switch synx"
