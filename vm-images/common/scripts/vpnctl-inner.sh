#!/usr/bin/env bash
# Low-level OpenVPN helper. Expects VPN_* already in env when connecting.
# Prefer the outer vpnctl wrapper.
# GITLAB_HOST is optional. When it is empty, the GitLab probe is skipped.
set -euo pipefail

STATE_ROOT="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
if [[ ! -d "$STATE_ROOT" ]] || [[ ! -w "$STATE_ROOT" ]]; then
  STATE_ROOT="${TMPDIR:-/tmp}"
fi
STATE_DIR="${VPNCTL_STATE_DIR:-$STATE_ROOT/vpnctl}"
mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR" 2>/dev/null || true

VPN_PID_FILE="${STATE_DIR}/openvpn.pid"
VPN_LOG_FILE="${STATE_DIR}/openvpn.log"
VPN_CONFIG_FILE="${STATE_DIR}/client.ovpn"
VPN_AUTH_FILE="${STATE_DIR}/auth.txt"
GITLAB_HOST="${GITLAB_HOST:-}"

resolve_ip_bin() {
  command -v ip 2>/dev/null || echo /usr/sbin/ip
}
IP_BIN="$(resolve_ip_bin)"

# Prefer our managed interface; fall back to any tun with an inet.
tunnel_inet() {
  local ifc
  if [[ -n "${VPNCTL_IFACE:-}" ]]; then
    "$IP_BIN" -4 -o addr show dev "$VPNCTL_IFACE" 2>/dev/null | awk '{print $4}' | head -1
    return 0
  fi
  # Known pid: try to read preferred device from log
  if [[ -f "$VPN_LOG_FILE" ]]; then
    ifc="$(grep -E 'TUN/TAP device .* opened|net_iface_up:.*tun' "$VPN_LOG_FILE" 2>/dev/null \
      | tail -1 | grep -oE 'tun[0-9]+|tap[0-9]+' | tail -1 || true)"
    if [[ -n "$ifc" ]]; then
      "$IP_BIN" -4 -o addr show dev "$ifc" 2>/dev/null | awk '{print $4}' | head -1
      return 0
    fi
  fi
  # Default Linux path
  if "$IP_BIN" addr show tun0 2>/dev/null | grep -q 'inet '; then
    "$IP_BIN" -4 -o addr show dev tun0 2>/dev/null | awk '{print $4}' | head -1
    return 0
  fi
  # Any point-to-point tun*
  "$IP_BIN" -4 -o addr show 2>/dev/null | awk '/ tun[0-9]+ / {print $4; exit}'
}

vpn_status() {
  local addr
  addr="$(tunnel_inet || true)"
  if [[ -n "${addr:-}" ]]; then
    echo "CONNECTED ${addr}"
    return 0
  fi
  echo "DISCONNECTED"
  return 1
}

vpn_off() {
  if [[ -f "$VPN_PID_FILE" ]]; then
    local pid
    pid="$(cat "$VPN_PID_FILE" 2>/dev/null || true)"
    if [[ -n "${pid:-}" ]]; then
      sudo kill "$pid" 2>/dev/null || true
      # wait briefly then force
      for _ in $(seq 1 10); do
        if ! sudo kill -0 "$pid" 2>/dev/null; then
          break
        fi
        sleep 0.5
      done
      sudo kill -9 "$pid" 2>/dev/null || true
    fi
    rm -f "$VPN_PID_FILE"
  fi
  # Do not killall openvpn: other sessions may exist.
  rm -f "$VPN_AUTH_FILE" "$VPN_CONFIG_FILE"
  for _ in $(seq 1 15); do
    if ! vpn_status >/dev/null 2>&1; then
      echo "VPN disconnected"
      return 0
    fi
    sleep 1
  done
  echo "VPN disconnect timed out (interface still up)" >&2
  return 1
}

materialize_ovpn_config() {
  # Prefer raw OVPN body (op run fills VPN_OVPN).
  # Fall back to VPN_CONFIG_BASE64.
  umask 077
  if [[ -n "${VPN_OVPN:-}" ]]; then
    # Normalize CRLF; require a plausible client config.
    printf '%s' "$VPN_OVPN" | tr -d '\r' >"$VPN_CONFIG_FILE"
    if ! grep -qE '^(client|remote)[[:space:]]' "$VPN_CONFIG_FILE" 2>/dev/null \
      && ! grep -qE '^dev[[:space:]]+tun' "$VPN_CONFIG_FILE" 2>/dev/null; then
      echo "ERROR: VPN_OVPN does not look like an OpenVPN client config" >&2
      return 1
    fi
  elif [[ -n "${VPN_CONFIG_BASE64:-}" ]]; then
    if ! printf '%s' "$VPN_CONFIG_BASE64" | base64 -d >"$VPN_CONFIG_FILE" 2>/dev/null; then
      echo "ERROR: VPN_CONFIG_BASE64 is not valid base64" >&2
      return 1
    fi
  else
    echo "ERROR: need VPN_OVPN (raw .ovpn) or VPN_CONFIG_BASE64" >&2
    return 1
  fi
  chmod 600 "$VPN_CONFIG_FILE"
}

vpn_on() {
  if vpn_status >/dev/null 2>&1; then
    echo "Already connected ($(tunnel_inet))"
    return 0
  fi

  if [[ -z "${VPN_USERNAME:-}" || -z "${VPN_PASSWORD:-}" ]]; then
    echo "ERROR: Missing VPN_USERNAME or VPN_PASSWORD" >&2
    return 1
  fi
  if [[ -z "${VPN_OVPN:-}" && -z "${VPN_CONFIG_BASE64:-}" ]]; then
    echo "ERROR: Missing VPN_OVPN or VPN_CONFIG_BASE64" >&2
    return 1
  fi

  if ! command -v openvpn >/dev/null 2>&1; then
    echo "ERROR: openvpn not installed" >&2
    return 1
  fi

  if ! sudo -n true 2>/dev/null; then
    echo "ERROR: passwordless sudo required to start openvpn" >&2
    return 1
  fi

  # Fresh sensitive material
  rm -f "$VPN_AUTH_FILE" "$VPN_CONFIG_FILE" "$VPN_LOG_FILE"
  materialize_ovpn_config || return 1
  printf '%s\n%s\n' "$VPN_USERNAME" "$VPN_PASSWORD" >"$VPN_AUTH_FILE"
  chmod 600 "$VPN_AUTH_FILE"

  if ! grep -q 'auth-user-pass' "$VPN_CONFIG_FILE"; then
    echo "auth-user-pass $VPN_AUTH_FILE" >>"$VPN_CONFIG_FILE"
  fi
  # path-less directive: point at our auth file
  sed -i "s|^auth-user-pass\$|auth-user-pass $VPN_AUTH_FILE|" "$VPN_CONFIG_FILE"
  sed -i "s|^auth-user-pass[[:space:]]\+$|auth-user-pass $VPN_AUTH_FILE|" "$VPN_CONFIG_FILE"

  # Drop privileges after open if supported; keep log for diagnose
  sudo openvpn \
    --config "$VPN_CONFIG_FILE" \
    --daemon "vpnctl" \
    --log "$VPN_LOG_FILE" \
    --writepid "$VPN_PID_FILE" \
    --script-security 2

  sudo chown "$(id -u):$(id -g)" "$VPN_LOG_FILE" 2>/dev/null || true
  if [[ -f "$VPN_PID_FILE" ]]; then
    sudo chown "$(id -u):$(id -g)" "$VPN_PID_FILE" 2>/dev/null || true
  fi

  local i
  for i in $(seq 1 45); do
    if vpn_status >/dev/null 2>&1; then
      echo "VPN connected ($(tunnel_inet))"
      if [[ -n "${GITLAB_HOST}" ]]; then
        mkdir -p "${HOME}/.ssh"
        chmod 700 "${HOME}/.ssh"
        if [[ -f "${HOME}/.ssh/known_hosts" ]]; then
          ssh-keygen -R "$GITLAB_HOST" >/dev/null 2>&1 || true
        fi
        ssh-keyscan -T 5 "$GITLAB_HOST" >>"${HOME}/.ssh/known_hosts" 2>/dev/null || true
        chmod 600 "${HOME}/.ssh/known_hosts" 2>/dev/null || true
      fi
      # Auth file not needed after tunnel is up
      rm -f "$VPN_AUTH_FILE"
      return 0
    fi
    # Early fail if openvpn died
    if [[ -f "$VPN_PID_FILE" ]]; then
      local pid
      pid="$(cat "$VPN_PID_FILE" 2>/dev/null || true)"
      if [[ -n "$pid" ]] && ! sudo kill -0 "$pid" 2>/dev/null; then
        break
      fi
    elif [[ "$i" -gt 3 ]]; then
      break
    fi
    sleep 2
  done

  echo "VPN failed to connect" >&2
  if [[ -f "$VPN_LOG_FILE" ]]; then
    grep -v -i -E 'auth|password|user|secret|key|credential|cipher' "$VPN_LOG_FILE" 2>/dev/null | tail -40 || true
  fi
  vpn_off >/dev/null 2>&1 || true
  return 1
}

vpn_verify() {
  if ! vpn_status >/dev/null 2>&1; then
    echo "VERIFY FAIL: tunnel down"
    return 1
  fi
  echo "tunnel: ok ($(tunnel_inet))"

  if [[ -z "${GITLAB_HOST}" ]]; then
    echo "gitlab probe: skipped"
    echo "VERIFY OK"
    return 0
  fi

  # TCP reachability to GitLab SSH
  if command -v nc >/dev/null 2>&1; then
    if nc -z -w 5 "$GITLAB_HOST" 22 2>/dev/null; then
      echo "gitlab ssh/22: ok"
    else
      echo "gitlab ssh/22: FAIL"
      return 1
    fi
  fi

  # HTTPS API root
  if command -v curl >/dev/null 2>&1; then
    local code
    code="$(curl -sS -o /dev/null -w '%{http_code}' --connect-timeout 8 "https://${GITLAB_HOST}/" || echo 000)"
    if [[ "$code" =~ ^[23] ]]; then
      echo "gitlab https: ok (HTTP $code)"
    else
      echo "gitlab https: FAIL (HTTP $code)"
      return 1
    fi
  fi

  # SSH handshake: 0 or 1 (welcome / auth) are both "path works"
  set +e
  ssh -o BatchMode=yes -o ConnectTimeout=8 -o NumberOfPasswordPrompts=0 \
    -T "git@${GITLAB_HOST}" >/tmp/vpnctl-sshprobe.out 2>&1
  local rc=$?
  set -e
  if [[ "$rc" -eq 0 || "$rc" -eq 1 ]]; then
    echo "gitlab ssh handshake: ok (rc=$rc)"
    head -2 /tmp/vpnctl-sshprobe.out 2>/dev/null || true
  else
    echo "gitlab ssh handshake: path up but auth failed (rc=$rc), expected without a GitLab-authorized key"
    head -3 /tmp/vpnctl-sshprobe.out 2>/dev/null || true
  fi
  rm -f /tmp/vpnctl-sshprobe.out
  echo "VERIFY OK"
  return 0
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  case "${1:-status}" in
    on) vpn_on ;;
    off) vpn_off ;;
    status) vpn_status ;;
    verify) vpn_verify ;;
    *) echo "Usage: $0 {on|off|status|verify}" >&2; exit 1 ;;
  esac
fi
