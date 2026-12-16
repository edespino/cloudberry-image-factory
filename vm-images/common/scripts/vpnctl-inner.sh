#!/usr/bin/env bash
# Low-level OpenVPN helper. Expects VPN_* already in env when connecting.
# Prefer the outer vpnctl wrapper.
# GITLAB_HOST is optional. When it is empty, host trust and the GitLab
# probe are skipped. Existing known_hosts lines are never removed.
# A new line is added only from a host-supplied known_hosts file, or from
# a scan whose fingerprint matches GITLAB_HOST_FINGERPRINT.
set -euo pipefail

die() { echo "ERROR: $*" >&2; exit 1; }

file_owner() {
  local out
  if out="$(stat -c '%u' "$1" 2>/dev/null)" && [[ "$out" =~ ^[0-9]+$ ]]; then
    printf '%s' "$out"
    return 0
  fi
  if out="$(stat -f '%u' "$1" 2>/dev/null)" && [[ "$out" =~ ^[0-9]+$ ]]; then
    printf '%s' "$out"
    return 0
  fi
  return 1
}

file_mode() {
  local out
  if out="$(stat -c '%a' "$1" 2>/dev/null)" && [[ "$out" =~ ^[0-9]+$ ]]; then
    printf '%s' "$out"
    return 0
  fi
  if out="$(stat -f '%OLp' "$1" 2>/dev/null)" && [[ "$out" =~ ^[0-9]+$ ]]; then
    printf '%s' "$out"
    return 0
  fi
  return 1
}

mode_is_private() {
  local mode="$1" grp oth
  [[ "$mode" =~ ^[0-9]+$ ]] || return 1
  mode=$((10#$mode))
  oth=$((mode % 10))
  grp=$(((mode / 10) % 10))
  [[ "$oth" -eq 0 && "$grp" -eq 0 ]]
}

runtime_root_private() {
  local root="$1" owner mode
  [[ -n "$root" && "$root" == /* && ! -L "$root" && -d "$root" ]] || return 1
  owner="$(file_owner "$root")" || return 1
  mode="$(file_mode "$root")" || return 1
  [[ "$owner" == "$(id -u)" ]] || return 1
  mode_is_private "$mode" || return 1
  [[ -w "$root" && -x "$root" ]] || return 1
}

ensure_private_dir() {
  local dir="$1" owner mode parent
  [[ "$dir" == /* ]] || die "state dir must be absolute"
  if [[ -L "$dir" ]]; then
    die "refusing state dir symlink"
  fi
  if [[ -e "$dir" && ! -d "$dir" ]]; then
    die "state path is not a directory"
  fi
  parent="$(dirname "$dir")"
  if [[ -L "$parent" ]]; then
    die "refusing state dir parent symlink"
  fi
  if [[ ! -d "$parent" ]]; then
    mkdir -p -m 700 "$parent" || die "cannot create state dir parent"
  fi
  if [[ ! -d "$dir" ]]; then
    mkdir -m 700 "$dir" || die "cannot create state dir"
  fi
  if [[ -L "$dir" || ! -d "$dir" ]]; then
    die "refusing state dir symlink"
  fi
  owner="$(file_owner "$dir")" || die "cannot stat state dir"
  [[ "$owner" == "$(id -u)" ]] || die "refusing state dir (owner uid mismatch)"
  mode="$(file_mode "$dir")" || die "cannot stat state dir"
  mode=$((10#$mode))
  # Do not chmod an existing directory into acceptance. A shared directory
  # can hold files planted before the mode change.
  [[ "$mode" -eq 700 ]] || die "refusing state dir (mode ${mode}; require 700)"
}

init_state() {
  local root dir
  umask 077
  if [[ -z "${STATE_DIR:-}" ]]; then
    if [[ -n "${VPNCTL_STATE_DIR:-}" ]]; then
      dir="${VPNCTL_STATE_DIR}"
    else
      root="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
      if runtime_root_private "$root"; then
        dir="${root}/vpnctl"
      else
        [[ -n "${HOME:-}" ]] || die "no private runtime dir and HOME is unset"
        dir="${HOME}/.local/state/vpnctl"
      fi
    fi
    STATE_DIR="$dir"
  fi
  ensure_private_dir "$STATE_DIR"
  VPN_PID_FILE="${STATE_DIR}/openvpn.pid"
  VPN_LOG_FILE="${STATE_DIR}/openvpn.log"
  VPN_CONFIG_FILE="${STATE_DIR}/client.ovpn"
  VPN_AUTH_FILE="${STATE_DIR}/auth.txt"
  SSH_PROBE_FILE="${STATE_DIR}/sshprobe.out"
}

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
  init_state
  local addr
  addr="$(tunnel_inet || true)"
  if [[ -n "${addr:-}" ]]; then
    echo "CONNECTED ${addr}"
    return 0
  fi
  echo "DISCONNECTED"
  return 1
}

process_exists() {
  local pid="$1"
  if [[ -d "/proc/${pid}" ]]; then
    return 0
  fi
  ps -p "$pid" >/dev/null 2>&1
}

pid_is_our_openvpn() {
  local pid="$1"
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  # openvpn is started with sudo, so the daemon is root. readlink of
  # /proc/pid/exe requires PTRACE_MODE_READ_FSCREDS, which the caller
  # does not have. Inspect as root. The fields stay exact: only a
  # record terminator is removed, and empty argv fields stay in place.
  sudo -n python3 -c '
import os, sys
pid, config, pidfile = sys.argv[1:]
base = "/proc/" + pid
try:
    exe = os.readlink(base + "/exe")
    comm = open(base + "/comm", "rb").read()
    raw = open(base + "/cmdline", "rb").read()
except OSError:
    raise SystemExit(1)
deleted = " (deleted)"
if exe.endswith(deleted):
    exe = exe[: -len(deleted)]
if os.path.basename(exe) != "openvpn":
    raise SystemExit(1)
if comm.endswith(b"\n"):
    comm = comm[:-1]
if comm != b"openvpn":
    raise SystemExit(1)
if raw.endswith(b"\0"):
    raw = raw[:-1]
args = raw.split(b"\0")
if not args or os.path.basename(args[0]) != b"openvpn":
    raise SystemExit(1)
config_b = os.fsencode(config)
pidfile_b = os.fsencode(pidfile)

def paired(flag, value):
    return any(
        args[index] == flag and index + 1 < len(args) and args[index + 1] == value
        for index in range(len(args) - 1)
    )

if not (
    paired(b"--config", config_b)
    and paired(b"--daemon", b"vpnctl")
    and paired(b"--writepid", pidfile_b)
):
    raise SystemExit(1)
' "$pid" "$VPN_CONFIG_FILE" "$VPN_PID_FILE"
}

# The selected root is the exported value, including a trailing LF.
# Command substitution would remove those LFs. Placement and cleanup
# both use this so a start and a stop see the same bytes.
set_auth_parent() {
  printf -v "$1" '%s' "${VPNCTL_AUTH_ROOT:-/run/vpnctl}"
}

# Absolute, no trailing slash, no empty, "." or ".." component. "foo..bar"
# is a name, not a parent-directory escape, and stays allowed.
auth_root_ok() {
  local parent="$1" rest part
  [[ "$parent" == /* && "$parent" != */ ]] || return 1
  rest="${parent#/}"
  while [[ -n "$rest" ]]; do
    part="${rest%%/*}"
    [[ -n "$part" && "$part" != "." && "$part" != ".." ]] || return 1
    if [[ "$rest" == "$part" ]]; then
      return 0
    fi
    rest="${rest#*/}"
  done
  return 1
}

# Walk from / with O_NOFOLLOW. A symlink ancestor must not redirect the unlink.
# Missing auth.txt is success. unlink removes a symlink and does not follow it.
delete_relocated_auth() {
  local parent="$1" token="$2"
  sudo -n python3 -c '
import os, sys
parent, token = sys.argv[1], sys.argv[2]
hexdigits = "0123456789abcdef"
if len(token) != 32 or any(ch not in hexdigits for ch in token):
    raise SystemExit(1)
if not parent.startswith("/") or parent.endswith("/") or "\0" in parent:
    raise SystemExit(1)
flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
try:
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
except OSError:
    raise SystemExit(1)
try:
    for part in parent.split("/"):
        if part == "":
            continue
        if part == "." or part == "..":
            raise SystemExit(1)
        try:
            nxt = os.open(part, flags, dir_fd=fd)
        except FileNotFoundError:
            raise SystemExit(0)
        except OSError:
            raise SystemExit(1)
        os.close(fd)
        fd = nxt
    try:
        child = os.open(token, flags, dir_fd=fd)
    except FileNotFoundError:
        raise SystemExit(0)
    except OSError:
        raise SystemExit(1)
    try:
        try:
            os.unlink("auth.txt", dir_fd=child)
        except FileNotFoundError:
            pass
        except OSError:
            raise SystemExit(1)
    finally:
        os.close(child)
    try:
        os.rmdir(token, dir_fd=fd)
    except OSError:
        pass
finally:
    os.close(fd)
' "$parent" "$token"
}

# 0 when rootf is exactly parent, with no NUL.
# 1 when a NUL is present or the read fails. Bash read stops at NUL,
# so the bytes before it are not the record.
# 2 when the file is a different path.
cmp_auth_root_record() {
  local rootf="$1" parent="$2" recorded rc
  recorded=""
  rc=0
  IFS= read -r -d '' recorded < "$rootf" || rc=$?
  if [[ "$rc" -ne 1 ]]; then
    return 1
  fi
  if [[ "$recorded" != "$parent" ]]; then
    return 2
  fi
  return 0
}

# auth.root is the parent that created the token, with no trailing
# newline. Cleanup may drop a stale pointer only after this path is
# the selected root. A symlink is refused.
record_auth_root() {
  local parent="$1" rootf rc
  rootf="${STATE_DIR}/auth.root"
  if [[ -L "$rootf" || ( -e "$rootf" && ! -f "$rootf" ) ]]; then
    echo "ERROR: refusing auth root record" >&2
    return 1
  fi
  if [[ -f "$rootf" ]]; then
    rc=0
    cmp_auth_root_record "$rootf" "$parent" || rc=$?
    case "$rc" in
      0) return 0 ;;
      1)
        echo "ERROR: refusing auth root record" >&2
        return 1
        ;;
      *)
        echo "ERROR: refusing auth root" >&2
        return 1
        ;;
    esac
  fi
  if ! printf '%s' "$parent" > "$rootf"; then
    return 1
  fi
  chmod 600 "$rootf"
}

abandon_auth_dir() {
  local parent="$1" token="$2" loc raw bytes
  [[ "$token" =~ ^[0-9a-f]{32}$ ]] || {
    echo "ERROR: refusing unexpected auth location" >&2
    return 1
  }
  if ! record_auth_root "$parent"; then
    return 1
  fi
  loc="${STATE_DIR}/auth.location"
  if [[ -L "$loc" || ( -e "$loc" && ! -f "$loc" ) ]]; then
    echo "ERROR: refusing auth location symlink" >&2
    return 1
  fi
  if [[ -f "$loc" ]]; then
    raw="$(tr -cd '0-9a-f' < "$loc" 2>/dev/null || true)"
    bytes="$(wc -c < "$loc" | awk '{print $1}')"
    if [[ "$raw" != "$token" || "$bytes" != 32 ]]; then
      echo "ERROR: refusing unexpected auth location" >&2
      return 1
    fi
  else
    # Record the token before deletion so a later off can retry.
    if ! printf '%s' "$token" > "$loc"; then
      return 1
    fi
    if ! chmod 600 "$loc"; then
      return 1
    fi
  fi
  if [[ -L "$parent" || -L "${parent}/${token}" ]]; then
    echo "ERROR: refusing auth path symlink" >&2
    return 1
  fi
  if ! delete_relocated_auth "$parent" "$token"; then
    echo "ERROR: auth file was not removed" >&2
    return 1
  fi
  rm -f -- "$loc" "${STATE_DIR}/auth.root"
}

# Return 0 when auth.root is absent or its bytes are exactly the
# selected parent. A trailing LF on the exported value is part of
# that parent. A symlink, a non-file, or a different path returns 1.
# This reads only. Callers must run it before sudo and before any delete.
auth_root_record_ok() {
  local parent rootf rc
  set_auth_parent parent
  rootf="${STATE_DIR}/auth.root"
  [[ -e "$rootf" || -L "$rootf" ]] || return 0
  if [[ -L "$rootf" || ! -f "$rootf" ]]; then
    echo "ERROR: refusing auth root record" >&2
    return 1
  fi
  rc=0
  cmp_auth_root_record "$rootf" "$parent" || rc=$?
  case "$rc" in
    0) return 0 ;;
    1)
      echo "ERROR: refusing auth root record" >&2
      return 1
      ;;
    *)
      echo "ERROR: refusing auth root" >&2
      return 1
      ;;
  esac
}

remove_vpn_secrets() {
  local loc token raw bytes parent rootf rc
  if ! auth_root_record_ok; then
    return 1
  fi
  rm -f "$VPN_AUTH_FILE" "$VPN_CONFIG_FILE"
  loc="${STATE_DIR}/auth.location"
  [[ -e "$loc" || -L "$loc" ]] || return 0
  if [[ -L "$loc" || ! -f "$loc" ]]; then
    echo "ERROR: refusing auth location symlink" >&2
    return 1
  fi
  raw="$(tr -cd '0-9a-f' < "$loc" 2>/dev/null || true)"
  bytes="$(wc -c < "$loc" | awk '{print $1}')"
  if [[ ! "$raw" =~ ^[0-9a-f]{32}$ || "$bytes" != 32 ]]; then
    echo "ERROR: refusing unexpected auth location" >&2
    return 1
  fi
  token="$raw"
  set_auth_parent parent
  if ! auth_root_ok "$parent"; then
    echo "ERROR: refusing auth root" >&2
    return 1
  fi
  if [[ -L "$parent" || -L "${parent}/${token}" ]]; then
    echo "ERROR: refusing auth path symlink" >&2
    return 1
  fi
  rootf="${STATE_DIR}/auth.root"
  if [[ -e "$rootf" || -L "$rootf" ]]; then
    if [[ -L "$rootf" || ! -f "$rootf" ]]; then
      echo "ERROR: refusing auth root record" >&2
      return 1
    fi
    rc=0
    cmp_auth_root_record "$rootf" "$parent" || rc=$?
    # A different root is not the original. Do not delete and do not
    # drop the pointer. Missing-token success applies only here, after
    # the recorded path matches the selected parent. A NUL is not a match.
    case "$rc" in
      0) ;;
      1)
        echo "ERROR: refusing auth root record" >&2
        return 1
        ;;
      *)
        echo "ERROR: refusing auth root" >&2
        return 1
        ;;
    esac
    if ! delete_relocated_auth "$parent" "$token"; then
      echo "ERROR: auth file was not removed" >&2
      return 1
    fi
    rm -f "$loc" "$rootf"
    return 0
  fi
  # No record. Delete only when this parent still holds the token
  # directory. A missing directory is not proof of the original root.
  if [[ -d "${parent}/${token}" && ! -L "${parent}/${token}" ]]; then
    if ! delete_relocated_auth "$parent" "$token"; then
      echo "ERROR: auth file was not removed" >&2
      return 1
    fi
    rm -f "$loc"
    return 0
  fi
  echo "ERROR: auth file was not removed" >&2
  return 1
}

# Create the auth directory and file on the descriptors opened with
# O_NOFOLLOW. A later path lookup could follow a symlink that cleanup rejects.
# Every directory from / through the auth root must be searchable after
# OpenVPN drops privileges. A profile group replaces supplementary groups.
# With no group directive the leftover group is 0.
place_auth_tree() {
  sudo -n python3 -c '
# walk-auth-root
import os, pwd, grp, stat, sys
parent, token, src, uid_s, user, group = sys.argv[1:]
try:
    uid = int(uid_s)
except ValueError:
    raise SystemExit(1)
hexdigits = "0123456789abcdef"
if len(token) != 32 or any(ch not in hexdigits for ch in token):
    raise SystemExit(1)
if (
    not parent.startswith("/")
    or parent.endswith("/")
    or "\0" in parent
    or "\0" in src
):
    raise SystemExit(1)
try:
    if user.isdigit():
        record = pwd.getpwuid(uid)
    else:
        record = pwd.getpwnam(user)
    if record.pw_uid != uid:
        raise KeyError
except (KeyError, OSError, OverflowError):
    raise SystemExit(1)
if group == "":
    drop_gid = 0
else:
    try:
        drop_gid = grp.getgrnam(group).gr_gid
    except (KeyError, OverflowError, ValueError, OSError):
        sys.stderr.write("ERROR: VPN profile group is not a local group\n")
        raise SystemExit(1)

def searchable(info):
    mode = stat.S_IMODE(info.st_mode)
    if info.st_uid == uid:
        return mode & 0o100
    if info.st_gid == drop_gid:
        return mode & 0o010
    return mode & 0o001

flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
try:
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
except OSError:
    raise SystemExit(1)
try:
    if not searchable(os.fstat(fd)):
        sys.stderr.write("ERROR: auth root is not traversable by the profile user\n")
        raise SystemExit(1)
    parts = [part for part in parent.split("/") if part != ""]
    if not parts:
        raise SystemExit(1)
    for part in parts:
        if part == "." or part == "..":
            raise SystemExit(1)
        try:
            nxt = os.open(part, flags, dir_fd=fd)
        except FileNotFoundError:
            try:
                os.mkdir(part, 0o711, dir_fd=fd)
                nxt = os.open(part, flags, dir_fd=fd)
                os.fchmod(nxt, 0o711)
            except OSError:
                raise SystemExit(1)
        except OSError:
            sys.stderr.write("ERROR: refusing auth root symlink\n")
            raise SystemExit(1)
        os.close(fd)
        fd = nxt
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode) or not searchable(info):
            sys.stderr.write("ERROR: auth root is not traversable by the profile user\n")
            raise SystemExit(1)
    child = None
    auth = None
    ok = False
    try:
        try:
            os.mkdir(token, 0o700, dir_fd=fd)
            child = os.open(token, flags, dir_fd=fd)
        except OSError:
            raise SystemExit(1)
        try:
            os.fchown(child, uid, -1)
            os.fchmod(child, 0o700)
            info = os.fstat(child)
            if info.st_uid != uid or stat.S_IMODE(info.st_mode) != 0o700:
                raise OSError
            auth = os.open(
                "auth.txt",
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o400,
                dir_fd=child,
            )
            with open(src, "rb") as handle:
                data = handle.read()
            if os.write(auth, data) != len(data):
                raise OSError
            os.fchown(auth, uid, -1)
            os.fchmod(auth, 0o400)
            info = os.fstat(auth)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != uid
                or stat.S_IMODE(info.st_mode) != 0o400
            ):
                raise OSError
            ok = True
        except (OSError, OverflowError):
            sys.stderr.write("ERROR: auth file owner is not the profile user\n")
            raise SystemExit(1)
    finally:
        if auth is not None:
            os.close(auth)
            if not ok:
                try:
                    os.remove("auth.txt", dir_fd=child)
                except OSError:
                    pass
        if child is not None:
            os.close(child)
        if not ok:
            try:
                os.rmdir(token, dir_fd=fd)
            except OSError:
                pass
finally:
    os.close(fd)
' "$1" "$2" "$3" "$4" "$5" "$6"
}

# Hold one pidfd from the check through escalation. A later open of the
# numeric pid can name a replacement process.
signal_our_openvpn() {
  local pid="$1"
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  sudo -n python3 -c '
import os, signal, sys, time
pid_s, config, pidfile = sys.argv[1:]
try:
    pid = int(pid_s)
except ValueError:
    raise SystemExit(1)
try:
    pidfd = os.pidfd_open(pid, 0)
except (AttributeError, OSError):
    raise SystemExit(1)
try:
    base = "/proc/" + pid_s
    try:
        exe = os.readlink(base + "/exe")
        comm = open(base + "/comm", "rb").read()
        raw = open(base + "/cmdline", "rb").read()
    except OSError:
        raise SystemExit(1)
    deleted = " (deleted)"
    if exe.endswith(deleted):
        exe = exe[: -len(deleted)]
    if os.path.basename(exe) != "openvpn":
        raise SystemExit(1)
    if comm.endswith(b"\n"):
        comm = comm[:-1]
    if comm != b"openvpn":
        raise SystemExit(1)
    if raw.endswith(b"\0"):
        raw = raw[:-1]
    args = raw.split(b"\0")
    if not args or os.path.basename(args[0]) != b"openvpn":
        raise SystemExit(1)
    config_b = os.fsencode(config)
    pidfile_b = os.fsencode(pidfile)

    def paired(flag, value):
        return any(
            args[index] == flag and index + 1 < len(args) and args[index + 1] == value
            for index in range(len(args) - 1)
        )

    if not (
        paired(b"--config", config_b)
        and paired(b"--daemon", b"vpnctl")
        and paired(b"--writepid", pidfile_b)
    ):
        raise SystemExit(1)
    signal.pidfd_send_signal(pidfd, signal.SIGTERM)
    for _ in range(10):
        try:
            signal.pidfd_send_signal(pidfd, 0)
        except OSError:
            raise SystemExit(0)
        time.sleep(0.5)
    try:
        signal.pidfd_send_signal(pidfd, signal.SIGKILL)
    except OSError:
        pass
finally:
    os.close(pidfd)
' "$pid" "$VPN_CONFIG_FILE" "$VPN_PID_FILE"
}

vpn_off() {
  init_state
  # Stop before pid inspection. A changed root must not signal the
  # running tunnel or remove its pid file.
  if ! auth_root_record_ok; then
    return 1
  fi
  if [[ -f "$VPN_PID_FILE" ]]; then
    local pid
    pid="$(tr -cd '0-9' < "$VPN_PID_FILE" 2>/dev/null || true)"
    if [[ -n "${pid:-}" ]]; then
      if ! signal_our_openvpn "$pid" && process_exists "$pid"; then
        # The pid belongs to someone else. Do not signal it, but do not
        # leave the credential file from the crashed OpenVPN behind.
        echo "ERROR: pid ${pid} is not the vpnctl OpenVPN process; not signaling" >&2
        rm -f "$VPN_PID_FILE"
        remove_vpn_secrets || return 1
        return 1
      fi
    fi
    rm -f "$VPN_PID_FILE"
  fi
  # Do not killall openvpn: other sessions may exist.
  remove_vpn_secrets || return 1
  local _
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
    # Keep a carriage return. OpenVPN uses it as a separator, so deleting
    # one between a directive and its path glues them into one token.
    printf '%s' "$VPN_OVPN" >"$VPN_CONFIG_FILE"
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
  python3 - "$VPN_CONFIG_FILE" <<'PY'
import sys
path = sys.argv[1]
data = open(path, "rb").read()
if data and not data.endswith(b"\n"):
    with open(path, "ab") as handle:
        handle.write(b"\n")
PY
  chmod 600 "$VPN_CONFIG_FILE"
}

attach_auth_user_pass() {
  # Quote the auth path. OpenVPN splits an unquoted space into another
  # parameter, and a bare directive with only a comment still prompts.
  python3 - "$VPN_CONFIG_FILE" "$VPN_AUTH_FILE" <<'PY'
import os
import sys
path, auth = sys.argv[1], sys.argv[2]

def quote_openvpn_arg(raw):
    if not raw or b"\n" in raw or b"\r" in raw or b"\x00" in raw:
        raise SystemExit(1)
    # Single quotes take bytes literally, including a non-UTF-8 path.
    if b"'" not in raw:
        return b"'" + raw + b"'"
    out = bytearray(b'"')
    for byte in raw:
        if byte in b'\\" \t':
            out.append(ord("\\"))
        out.append(byte)
    out.append(ord('"'))
    return bytes(out)

# OpenVPN space() is C isspace: space, tab, newline, vertical tab,
# form feed, and carriage return. A form feed or a carriage return
# between the directive and the path is a separator, not part of the name.
space = b" \t\n\v\f\r"

def openvpn_params(line):
    params = []
    i = 0
    n = len(line)
    while i < n:
        while i < n and line[i] in space:
            i += 1
        if i >= n or line[i] in b"#;":
            break
        buf = bytearray()
        quote = line[i]
        if quote in b"'\"":
            i += 1
            while i < n and line[i] != quote:
                if quote == ord('"') and line[i] == ord("\\") and i + 1 < n:
                    i += 1
                buf.append(line[i])
                i += 1
            if i < n and line[i] == quote:
                i += 1
            params.append(bytes(buf))
            continue
        while i < n and line[i] not in space:
            if line[i] == ord("\\") and i + 1 < n:
                i += 1
            buf.append(line[i])
            i += 1
        params.append(bytes(buf))
    return params

def is_auth_user_pass(token):
    # A config file accepts the command-line form with the leading dashes.
    return token in (b"auth-user-pass", b"--auth-user-pass")

def without_doubledash(token):
    # bypass_doubledash strips a leading -- when the token is at least 3 bytes.
    if len(token) >= 3 and token.startswith(b"--"):
        return token[2:]
    return token

def inline_tag_name(params):
    # Any single token <tag> starts an inline file. The lines that follow
    # are file content, not directives, until the matching closer.
    if len(params) != 1:
        return None
    token = without_doubledash(params[0])
    if len(token) >= 2 and token.startswith(b"<") and token.endswith(b">"):
        return token[1:-1]
    return None

def is_inline_close(line, name):
    # The closer matches after leading whitespace, as a prefix, like strncmp.
    i = 0
    n = len(line)
    while i < n and line[i] in space:
        i += 1
    close = b"</" + name + b">"
    return line.startswith(close, i)

with open(path, "rb") as handle:
    data = handle.read()
if data and not data.endswith(b"\n"):
    data += b"\n"
lines = data.split(b"\n")[:-1]
out = []
seen = False
inline_name = None
quoted = quote_openvpn_arg(os.fsencode(auth))
# OpenVPN ignores a UTF-8 BOM only on the first line of the file.
bom = b"\xef\xbb\xbf"
for index, line in enumerate(lines):
    if inline_name is not None:
        out.append(line)
        if is_inline_close(line, inline_name):
            inline_name = None
        continue
    parsed = line[3:] if index == 0 and line.startswith(bom) else line
    params = openvpn_params(parsed)
    name = inline_tag_name(params)
    if name is not None:
        # Only <auth-user-pass> supplies VPN credentials. A password of
        # that text inside another block must not hide a later directive.
        out.append(line)
        if name == b"auth-user-pass":
            seen = True
        inline_name = name
        continue
    if params and is_auth_user_pass(params[0]) and len(params) == 1:
        out.append(b"auth-user-pass " + quoted)
        seen = True
    else:
        out.append(line)
        if params and is_auth_user_pass(params[0]):
            seen = True
if not seen:
    out.append(b"auth-user-pass " + quoted)
payload = b"\n".join(out) + b"\n"
fd = os.open(path, os.O_WRONLY)
try:
    if os.write(fd, payload) != len(payload):
        raise SystemExit(1)
    os.ftruncate(fd, len(payload))
finally:
    os.close(fd)
PY
}

require_gitlab_host() {
  [[ "${GITLAB_HOST}" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]] \
    || die "GITLAB_HOST must be a single hostname"
}

known_hosts_has_host() {
  local file="$1" host="$2"
  [[ -f "$file" && ! -L "$file" ]] || return 1
  if python3 - "$file" "$host" <<'PY'
import sys
path, host = sys.argv[1], sys.argv[2]
wanted = {host, "[%s]:22" % host}
markers = {"@cert-authority", "@revoked"}
with open(path, "r", encoding="utf-8", errors="replace") as fh:
    for raw in fh:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if not parts:
            continue
        idx = 1 if parts[0] in markers else 0
        if idx >= len(parts):
            continue
        names = parts[idx]
        if names.startswith("|"):
            continue
        for name in names.split(","):
            if name in wanted:
                raise SystemExit(0)
raise SystemExit(1)
PY
  then
    return 0
  fi
  # Hashed known_hosts lines are not plain text. -F looks up a host and
  # does not write the file.
  ssh-keygen -F "$host" -f "$file" >/dev/null 2>&1
}

gitlab_known_host_file() {
  if [[ -n "${GITLAB_KNOWN_HOST_FILE:-}" ]]; then
    printf '%s' "$GITLAB_KNOWN_HOST_FILE"
    return 0
  fi
  printf '%s' "${VPNCTL_CONFIG_DIR:-${HOME}/.config/vpnctl}/gitlab-known-host"
}

read_supplied_known_host() {
  local file="$1" host="$2" mode owner line
  [[ -f "$file" && ! -L "$file" ]] || return 1
  mode="$(file_mode "$file")" || die "cannot stat host key file"
  owner="$(file_owner "$file")" || die "cannot stat host key file"
  [[ "$owner" == "$(id -u)" ]] || die "refusing host key file (owner uid mismatch)"
  [[ "$mode" == "600" || "$mode" == "400" ]] || die "refusing host key file (mode ${mode}; require 600 or 400)"
  line="$(python3 - "$file" "$host" <<'PY'
import base64, sys
path, host = sys.argv[1], sys.argv[2]
allowed = {
    "ssh-ed25519",
    "ssh-rsa",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
}
wanted = {host, "[%s]:22" % host}
kept = []
with open(path, "r", encoding="utf-8", errors="replace") as fh:
    for raw in fh:
        text = raw.strip()
        if not text or text.startswith("#"):
            continue
        kept.append(text)
if len(kept) != 1:
    raise SystemExit(2)
parts = kept[0].split()
if len(parts) < 3:
    raise SystemExit(2)
name, keytype, blob = parts[0], parts[1], parts[2]
if name not in wanted or any(ch in name for ch in ",*?"):
    raise SystemExit(2)
if keytype not in allowed:
    raise SystemExit(2)
try:
    raw = base64.b64decode(blob, validate=True)
except Exception:
    raise SystemExit(2)
if not raw:
    raise SystemExit(2)
print("%s %s %s" % (name, keytype, blob))
PY
)" || return 1
  printf '%s' "$line"
}

scan_matching_host_key() {
  local out="${STATE_DIR}/keyscan.out" matched
  rm -f "$out"
  if ! ssh-keyscan -T 5 -t ed25519,ecdsa,rsa -- "$GITLAB_HOST" >"$out" 2>/dev/null; then
    rm -f "$out"
    echo "ERROR: host key scan failed; known_hosts unchanged" >&2
    return 1
  fi
  chmod 600 "$out" || {
    rm -f "$out"
    die "cannot protect keyscan output"
  }
  matched="$(python3 - "$out" "$GITLAB_HOST" "$GITLAB_HOST_FINGERPRINT" <<'PY'
import base64, hashlib, sys
path, host, fingerprint = sys.argv[1], sys.argv[2], sys.argv[3]
allowed = {
    "ssh-ed25519",
    "ssh-rsa",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
}

def norm(value):
    compact = "".join(value.split())
    if compact.lower().startswith("sha256:"):
        body = compact.split(":", 1)[1]
    else:
        body = compact
    return "SHA256:" + body.rstrip("=")

def fingerprint_of(blob):
    raw = base64.b64decode(blob, validate=True)
    digest = hashlib.sha256(raw).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")

want = norm(fingerprint)
found = []
with open(path, "r", encoding="utf-8", errors="replace") as fh:
    for raw in fh:
        text = raw.strip()
        if not text or text.startswith("#"):
            continue
        parts = text.split()
        if len(parts) < 3:
            continue
        names, keytype, blob = parts[0], parts[1], parts[2]
        if keytype not in allowed:
            continue
        hostnames = names.split(",")
        if host not in hostnames and ("[%s]:22" % host) not in hostnames:
            continue
        try:
            got = fingerprint_of(blob)
        except Exception:
            continue
        if got == want:
            found.append("%s %s %s" % (host, keytype, blob))
uniq = list(dict.fromkeys(found))
if len(uniq) != 1:
    raise SystemExit(1)
print(uniq[0])
PY
)" || {
    rm -f "$out"
    echo "ERROR: scanned key does not match the supplied fingerprint; known_hosts unchanged" >&2
    return 1
  }
  rm -f "$out"
  [[ -n "$matched" ]] || return 1
  printf '%s' "$matched"
}

install_gitlab_host_trust() {
  local kh supplied file
  [[ -n "${GITLAB_HOST}" ]] || return 0
  require_gitlab_host
  [[ -n "${HOME:-}" ]] || die "HOME is unset"
  init_state
  kh="${HOME}/.ssh/known_hosts"
  if [[ -L "${HOME}/.ssh" || -L "$kh" ]]; then
    die "refusing SSH trust symlink"
  fi
  if known_hosts_has_host "$kh" "$GITLAB_HOST"; then
    return 0
  fi
  supplied=""
  file="$(gitlab_known_host_file)"
  if [[ -f "$file" ]]; then
    supplied="$(read_supplied_known_host "$file" "$GITLAB_HOST")" || return 1
  elif [[ -n "${GITLAB_HOST_FINGERPRINT:-}" ]]; then
    supplied="$(scan_matching_host_key)" || return 1
  else
    echo "ERROR: no SSH trust for ${GITLAB_HOST}. Supply a known_hosts line or a fingerprint." >&2
    return 1
  fi
  [[ -n "$supplied" ]] || return 1
  if known_hosts_has_host "$kh" "$GITLAB_HOST"; then
    return 0
  fi
  if [[ -L "${HOME}/.ssh" || -L "$kh" ]]; then
    die "refusing SSH trust symlink"
  fi
  if [[ ! -d "${HOME}/.ssh" ]]; then
    mkdir -m 700 "${HOME}/.ssh" || die "cannot create ~/.ssh"
  fi
  [[ -d "${HOME}/.ssh" && ! -L "${HOME}/.ssh" ]] || die "refusing ~/.ssh"
  if [[ -e "$kh" ]]; then
    [[ -f "$kh" && ! -L "$kh" ]] || die "refusing known_hosts"
  elif [[ -L "$kh" ]]; then
    die "refusing known_hosts"
  fi
  # chmod runs only after the append. Doing it first would change the
  # mode when the open or the write fails.
  # O_CREAT|O_APPEND creates without truncating. The same write
  # carries a leading newline, so a concurrent partial record is not
  # joined to the GitLab line. A saved "already ends in newline"
  # decision would make ssh-keygen -F miss the host.
  # Called from if !, so set -e is off and a failed write returns.
  if ! python3 - "$kh" "$supplied" <<'PY'
import os
import sys
path, supplied = sys.argv[1], sys.argv[2]
line = supplied.encode("utf-8")
if line.endswith(b"\n"):
    line = line[:-1]
if b"\n" in line or not line:
    raise SystemExit(1)
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
try:
    payload = b"\n" + line + b"\n"
    if os.write(fd, payload) != len(payload):
        raise SystemExit(1)
finally:
    os.close(fd)
PY
  then
    return 1
  fi
  chmod 600 "$kh" || return 1
}

validate_profile_group() {
  # OpenVPN looks the group up by name. A token of digits is still a name.
  # Reject an unknown group before the credential file is created. That
  # includes a profile with no user directive and a user that is the caller.
  local group
  group="$(python3 - "$VPN_CONFIG_FILE" <<'PY'
import sys
path = sys.argv[1]
space = b" \t\n\v\f\r"
bom = b"\xef\xbb\xbf"

def params_of(line):
    params = []
    i = 0
    n = len(line)
    while i < n:
        while i < n and line[i] in space:
            i += 1
        if i >= n or line[i] in b"#;":
            break
        buf = bytearray()
        quote = line[i]
        if quote in b"'\"":
            i += 1
            while i < n and line[i] != quote:
                if quote == ord('"') and line[i] == ord("\\") and i + 1 < n:
                    i += 1
                buf.append(line[i])
                i += 1
            if i < n and line[i] == quote:
                i += 1
            params.append(bytes(buf))
            continue
        while i < n and line[i] not in space:
            if line[i] == ord("\\") and i + 1 < n:
                i += 1
            buf.append(line[i])
            i += 1
        params.append(bytes(buf))
    return params

def tag_name(token):
    if len(token) >= 3 and token.startswith(b"--"):
        token = token[2:]
    if len(token) >= 2 and token.startswith(b"<") and token.endswith(b">"):
        return token[1:-1]
    return None

def is_close(line, name):
    i = 0
    n = len(line)
    while i < n and line[i] in space:
        i += 1
    return line.startswith(b"</" + name + b">", i)

with open(path, "rb") as handle:
    data = handle.read()
if data and not data.endswith(b"\n"):
    data += b"\n"
lines = data.split(b"\n")[:-1]
chosen_group = None
inline = None
for index, line in enumerate(lines):
    if inline is not None:
        if is_close(line, inline):
            inline = None
        continue
    parsed = line[3:] if index == 0 and line.startswith(bom) else line
    params = params_of(parsed)
    if not params:
        continue
    name = tag_name(params[0])
    if name is not None and len(params) == 1:
        inline = name
        continue
    token = params[0][2:] if len(params[0]) >= 3 and params[0].startswith(b"--") else params[0]
    if token == b"group" and len(params) == 2:
        chosen_group = params[1]
if chosen_group is None:
    sys.exit(0)
sys.stdout.buffer.write(chosen_group)
PY
)" || return 1
  [[ -n "$group" ]] || return 0
  if [[ "$group" == *$'\n'* || "$group" == *$'\r'* ]]; then
    echo "ERROR: VPN profile group is not a local group name" >&2
    return 1
  fi
  [[ "$group" =~ ^[A-Za-z_][-A-Za-z0-9._]*$ || "$group" =~ ^[0-9]+$ ]] \
    || { echo "ERROR: VPN profile group is not a local group name" >&2; return 1; }
  if ! python3 - "$group" <<'PY'
import grp, sys
name = sys.argv[1]
try:
    grp.getgrnam(name)
except (KeyError, OverflowError, ValueError):
    raise SystemExit(1)
PY
  then
    echo "ERROR: VPN profile group is not a local group" >&2
    return 1
  fi
}

place_auth_for_drop_user() {
  # OpenVPN starts as root, then setuid()s to the profile user. With
  # auth-nocache and no server auth token it opens the auth file again
  # at renegotiation, as that uid. A mode 0600 file in the 0700 state
  # directory is readable by root and not by the dropped user.
  local drop_user drop_group drop_uid parent mode owner grp oth token dir src
  drop_group=""
  validate_profile_group || return 1
  drop_user="$(python3 - "$VPN_CONFIG_FILE" <<'PY'
import sys
path = sys.argv[1]
space = b" \t\n\v\f\r"
bom = b"\xef\xbb\xbf"

def params_of(line):
    params = []
    i = 0
    n = len(line)
    while i < n:
        while i < n and line[i] in space:
            i += 1
        if i >= n or line[i] in b"#;":
            break
        buf = bytearray()
        quote = line[i]
        if quote in b"'\"":
            i += 1
            while i < n and line[i] != quote:
                if quote == ord('"') and line[i] == ord("\\") and i + 1 < n:
                    i += 1
                buf.append(line[i])
                i += 1
            if i < n and line[i] == quote:
                i += 1
            params.append(bytes(buf))
            continue
        while i < n and line[i] not in space:
            if line[i] == ord("\\") and i + 1 < n:
                i += 1
            buf.append(line[i])
            i += 1
        params.append(bytes(buf))
    return params

def tag_name(token):
    if len(token) >= 3 and token.startswith(b"--"):
        token = token[2:]
    if len(token) >= 2 and token.startswith(b"<") and token.endswith(b">"):
        return token[1:-1]
    return None

def is_close(line, name):
    i = 0
    n = len(line)
    while i < n and line[i] in space:
        i += 1
    return line.startswith(b"</" + name + b">", i)

with open(path, "rb") as handle:
    data = handle.read()
if data and not data.endswith(b"\n"):
    data += b"\n"
lines = data.split(b"\n")[:-1]
chosen = None
chosen_group = None
inline = None
for index, line in enumerate(lines):
    if inline is not None:
        if is_close(line, inline):
            inline = None
        continue
    parsed = line[3:] if index == 0 and line.startswith(bom) else line
    params = params_of(parsed)
    if not params:
        continue
    name = tag_name(params[0])
    if name is not None and len(params) == 1:
        inline = name
        continue
    token = params[0][2:] if len(params[0]) >= 3 and params[0].startswith(b"--") else params[0]
    # options.c assigns username only when user has exactly one argument.
    # The group directive uses the same shape. The last of each wins.
    if token == b"user" and len(params) == 2:
        chosen = params[1]
    elif token == b"group" and len(params) == 2:
        chosen_group = params[1]
if chosen is None:
    sys.exit(0)
sys.stdout.buffer.write(chosen)
if chosen_group is not None:
    sys.stdout.buffer.write(b"\n")
    sys.stdout.buffer.write(chosen_group)
PY
)" || return 1
  [[ -n "$drop_user" ]] || return 0
  if [[ "$drop_user" == *$'\n'* ]]; then
    drop_group="${drop_user#*$'\n'}"
    drop_user="${drop_user%%$'\n'*}"
  fi
  if [[ "$drop_group" == *$'\n'* || "$drop_group" == *$'\r'* ]]; then
    echo "ERROR: VPN profile group is not a local group name" >&2
    return 1
  fi
  [[ "$drop_user" =~ ^[A-Za-z_][-A-Za-z0-9._]*$ || "$drop_user" =~ ^[0-9]+$ ]] \
    || { echo "ERROR: VPN profile user is not a local account name" >&2; return 1; }
  drop_uid="$(id -u "$drop_user" 2>/dev/null || true)"
  [[ -n "$drop_uid" && "$drop_uid" =~ ^[0-9]+$ ]] \
    || { echo "ERROR: VPN profile user is not a local account" >&2; return 1; }
  if [[ "$drop_uid" == "$(id -u)" ]]; then
    return 0
  fi
  if [[ -n "$drop_group" ]]; then
    [[ "$drop_group" =~ ^[A-Za-z_][-A-Za-z0-9._]*$ || "$drop_group" =~ ^[0-9]+$ ]] \
      || { echo "ERROR: VPN profile group is not a local group name" >&2; return 1; }
    if ! python3 - "$drop_group" <<'PY'
import grp, sys
name = sys.argv[1]
try:
    grp.getgrnam(name)
except (KeyError, OverflowError, ValueError):
    raise SystemExit(1)
PY
    then
      echo "ERROR: VPN profile group is not a local group" >&2
      return 1
    fi
  fi
  set_auth_parent parent
  auth_root_ok "$parent" \
    || { echo "ERROR: auth root must be an absolute directory" >&2; return 1; }
  # An existing root is checked here. A missing root is created on the
  # same descriptors that write the credential, mode 0711, so a symlink
  # cannot appear between the check and the create.
  if [[ -e "$parent" || -L "$parent" ]]; then
    if [[ -L "$parent" ]]; then
      echo "ERROR: refusing auth root symlink" >&2
      return 1
    fi
    if [[ ! -d "$parent" ]]; then
      echo "ERROR: auth root is not a directory" >&2
      return 1
    fi
    owner="$(file_owner "$parent")" || return 1
    mode="$(file_mode "$parent")" || return 1
    mode=$((10#$mode))
    grp=$(((mode / 10) % 10))
    oth=$((mode % 10))
    [[ $((grp & 2)) -eq 0 && $((oth & 2)) -eq 0 && $((oth & 1)) -eq 1 ]] \
      || { echo "ERROR: auth root is not a private traversable directory" >&2; return 1; }
    [[ "$owner" == 0 || "$owner" == "$(id -u)" ]] \
      || { echo "ERROR: auth root has an unexpected owner" >&2; return 1; }
  fi
  token="$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
  [[ "$token" =~ ^[0-9a-f]{32}$ ]] || return 1
  dir="${parent}/${token}"
  if [[ -e "$dir" || -L "$dir" ]]; then
    echo "ERROR: auth directory already exists" >&2
    return 1
  fi
  src="$VPN_AUTH_FILE"
  if ! place_auth_tree "$parent" "$token" "$src" "$drop_uid" "$drop_user" "$drop_group"; then
    # A failed create removes its own token directory. abandon records a
    # pointer first, so call it only when a directory is still there.
    if [[ -e "$dir" || -L "$dir" ]]; then
      abandon_auth_dir "$parent" "$token" || return 1
    fi
    return 1
  fi
  if ! record_auth_root "$parent"; then
    delete_relocated_auth "$parent" "$token" || true
    return 1
  fi
  if ! printf '%s' "$token" > "${STATE_DIR}/auth.location"; then
    abandon_auth_dir "$parent" "$token" || return 1
    return 1
  fi
  if ! chmod 600 "${STATE_DIR}/auth.location"; then
    abandon_auth_dir "$parent" "$token" || return 1
    return 1
  fi
  rm -f -- "$src"
  VPN_AUTH_FILE="${dir}/auth.txt"
}

vpn_on() {
  init_state
  if vpn_status >/dev/null 2>&1; then
    echo "Already connected ($(tunnel_inet))"
    if ! install_gitlab_host_trust; then
      echo "ERROR: GitLab SSH trust was not installed; known_hosts was left unchanged" >&2
      return 1
    fi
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

  # Fresh sensitive material. A previous relocated auth file is removed
  # here as well, not only the copy in the state directory.
  rm -f "$VPN_LOG_FILE"
  remove_vpn_secrets || return 1
  materialize_ovpn_config || return 1
  if ! validate_profile_group; then
    remove_vpn_secrets
    return 1
  fi
  printf '%s\n%s\n' "$VPN_USERNAME" "$VPN_PASSWORD" >"$VPN_AUTH_FILE"
  chmod 600 "$VPN_AUTH_FILE"
  # The tunnel is not up yet. A failed relocate must remove the credential
  # copy and any partial directory, not leave them for a later off.
  if ! place_auth_for_drop_user; then
    remove_vpn_secrets || return 1
    return 1
  fi

  # The relocated path is the selected root, including a trailing LF.
  # A quoter rejection must not leave that credential in place.
  if ! attach_auth_user_pass; then
    echo "ERROR: auth path cannot be passed to openvpn" >&2
    remove_vpn_secrets
    return 1
  fi

  # Drop privileges after open if supported; keep log for diagnose.
  # An immediate failure never reaches the wait loop, so clean up here.
  if ! sudo -n openvpn \
    --config "$VPN_CONFIG_FILE" \
    --daemon "vpnctl" \
    --log "$VPN_LOG_FILE" \
    --writepid "$VPN_PID_FILE" \
    --script-security 2
  then
    echo "ERROR: openvpn did not start" >&2
    vpn_off >/dev/null 2>&1 || true
    return 1
  fi

  sudo chown "$(id -u):$(id -g)" "$VPN_LOG_FILE" 2>/dev/null || true
  if [[ -f "$VPN_PID_FILE" ]]; then
    sudo chown "$(id -u):$(id -g)" "$VPN_PID_FILE" 2>/dev/null || true
  fi

  local i
  for i in $(seq 1 45); do
    if vpn_status >/dev/null 2>&1; then
      echo "VPN connected ($(tunnel_inet))"
      if ! install_gitlab_host_trust; then
        echo "ERROR: GitLab SSH trust was not installed; known_hosts was left unchanged" >&2
        vpn_off >/dev/null 2>&1 || true
        return 1
      fi
      # Keep auth.txt until disconnect. With auth-nocache and no server
      # auth token, OpenVPN purges the password and reads this file again
      # at TLS renegotiation.
      return 0
    fi
    # Early fail if our openvpn died
    if [[ -f "$VPN_PID_FILE" ]]; then
      local pid
      pid="$(tr -cd '0-9' < "$VPN_PID_FILE" 2>/dev/null || true)"
      if [[ -n "$pid" ]] && ! pid_is_our_openvpn "$pid"; then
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

classify_ssh_probe() {
  python3 - "$1" "$2" <<'PY'
import sys
text = open(sys.argv[1], encoding="utf-8", errors="replace").read()
rc = int(sys.argv[2])
low = text.lower()

def has(phrases):
    return any(phrase in low for phrase in phrases)

if has((
    "host key verification failed",
    "remote host identification has changed",
    "authenticity of host",
    "no ed25519 host key is known",
    "no ecdsa host key is known",
    "no rsa host key is known",
)):
    print("host-key")
elif has((
    "unable to negotiate",
    "no matching host key",
    "no matching key exchange",
    "no matching mac",
    "no matching cipher",
    "kex_exchange_identification",
    "algorithm negotiation failed",
)):
    print("negotiation")
elif has((
    "connection refused",
    "connection timed out",
    "operation timed out",
    "no route to host",
    "network is unreachable",
    "could not resolve hostname",
    "name or service not known",
    "temporary failure in name resolution",
    "connection reset by peer",
)):
    print("transport")
elif "permission denied" in low and (
    "connect to host" in low or "permission denied (" not in low
):
    print("transport")
elif has(("successfully authenticated", "welcome to gitlab")) or rc == 0:
    print("authenticated")
elif (
    "permission denied (publickey" in low
    or "permission denied (password" in low
    or "permission denied (keyboard-interactive" in low
    or "permission denied (hostbased" in low
    or "permission denied (gssapi" in low
    or "authentication failed" in low
):
    print("auth-rejected")
elif has(("connection closed",)):
    print("transport")
else:
    print("unrecognized")
PY
}

vpn_verify() {
  init_state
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
  require_gitlab_host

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

  : >"$SSH_PROBE_FILE"
  chmod 600 "$SSH_PROBE_FILE"
  set +e
  ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no \
    -o ConnectTimeout=8 -o NumberOfPasswordPrompts=0 \
    -o PreferredAuthentications=publickey \
    -T "git@${GITLAB_HOST}" >"$SSH_PROBE_FILE" 2>&1
  local rc=$?
  set -e
  local class
  class="$(classify_ssh_probe "$SSH_PROBE_FILE" "$rc" 2>/dev/null || echo unrecognized)"
  rm -f "$SSH_PROBE_FILE"
  case "$class" in
    authenticated|auth-rejected)
      echo "gitlab ssh handshake: ok (${class})"
      ;;
    host-key|negotiation|transport|unrecognized)
      echo "gitlab ssh handshake: FAIL ${class}"
      return 1
      ;;
    *)
      echo "gitlab ssh handshake: FAIL unrecognized"
      return 1
      ;;
  esac
  echo "VERIFY OK"
  return 0
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  init_state
  case "${1:-status}" in
    on) vpn_on ;;
    off) vpn_off ;;
    status) vpn_status ;;
    verify) vpn_verify ;;
    *) echo "Usage: $0 {on|off|status|verify}" >&2; exit 1 ;;
  esac
fi
