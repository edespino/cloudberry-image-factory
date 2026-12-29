#!/bin/bash
set -euo pipefail

# ok: the options line has console=ttyS0,115200n8 as its own field.
# missing: that field is absent and no other console= field is present.
# bad: some console= field is not the serial token.
# many: the entry does not have exactly one options line.
# Linux next_arg: a wrapping quote is not part of the value, and a
# quote inside the parameter name stays there. A backslash is literal.
# parse_args stops at a field that is --. Later fields go to init.
note_loader_arg() {
  local arg quoted ends_quote param val has_eq
  arg=$1
  [ -n "${arg}" ] || return 0
  quoted=0
  if [ "${arg%"${arg#?}"}" = '"' ]; then
    quoted=1
    arg=${arg#?}
  fi
  ends_quote=0
  if [ -n "${arg}" ] && [ "${arg#"${arg%?}"}" = '"' ]; then
    ends_quote=1
  fi
  case "${arg}" in
    *=*)
      param=${arg%%=*}
      val=${arg#*=}
      has_eq=1
      ;;
    *)
      param=${arg}
      val=
      has_eq=0
      ;;
  esac
  if [ "${has_eq}" -eq 1 ] && [ -n "${val}" ] && [ "${val%"${val#?}"}" = '"' ]; then
    val=${val#?}
    if [ "${ends_quote}" -eq 1 ]; then
      val=${val%\"}
      ends_quote=0
    fi
  fi
  if [ "${quoted}" -eq 1 ] && [ "${ends_quote}" -eq 1 ]; then
    if [ "${has_eq}" -eq 1 ]; then
      val=${val%\"}
    else
      param=${param%\"}
    fi
  fi
  # A field that is -- ends the kernel command line. Return 2 so the
  # caller does not read fields that init receives.
  if [ "${has_eq}" -eq 0 ] && [ "${param}" = "--" ]; then
    return 2
  fi
  if [ "${has_eq}" -eq 1 ] && [ "${param}" = "console" ]; then
    if [ "${val}" = "ttyS0,115200n8" ]; then
      have_console=1
    else
      bad_console=1
    fi
  fi
}

# systemd-boot ends a line at CR or LF, trims spaces and tabs, then
# drops one matching double quote when that quote wraps the whole
# options value. systemd-boot 260 and newer also drops a matching
# single quote. loader_single_quote records that. An inserted token
# stays inside the pair the loader removes.
prepare_loader_cmdline() {
  local line char last mark
  line=$1
  case "${line}" in
    *$'\r'*)
      line=${line%%$'\r'*}
      ;;
  esac
  mark=$(printf '\t')
  while [ -n "${line}" ]; do
    char=${line%"${line#?}"}
    if [ "${char}" != " " ] && [ "${char}" != "${mark}" ]; then
      break
    fi
    line=${line#?}
  done
  while [ -n "${line}" ]; do
    char=${line#"${line%?}"}
    if [ "${char}" != " " ] && [ "${char}" != "${mark}" ]; then
      break
    fi
    line=${line%?}
  done
  line=${line#options}
  while [ -n "${line}" ]; do
    char=${line%"${line#?}"}
    if [ "${char}" != " " ] && [ "${char}" != "${mark}" ]; then
      break
    fi
    line=${line#?}
  done
  outer_quote=
  if [ -n "${line}" ]; then
    char=${line%"${line#?}"}
    last=${line#"${line%?}"}
    if [ "${char}" = "${last}" ] && [ "${char}" = '"' ]; then
      outer_quote=${char}
      line=${line#?}
      line=${line%?}
    elif [ "${loader_single_quote:-0}" -eq 1 ] && [ "${char}" = "${last}" ] && [ "${char}" = "'" ]; then
      outer_quote=${char}
      line=${line#?}
      line=${line%?}
    fi
  fi
  cmdline=${line}
}

# systemd-boot trims only space and tab, then splits the key on
# space or tab. A vertical tab is not that separator. A line whose
# value trims away is not a directive.
loader_options_directive() {
  local line char mark key rest
  line=$1
  mark=$(printf '\t')
  while [ -n "${line}" ]; do
    char=${line%"${line#?}"}
    if [ "${char}" != " " ] && [ "${char}" != "${mark}" ]; then
      break
    fi
    line=${line#?}
  done
  while [ -n "${line}" ]; do
    char=${line#"${line%?}"}
    if [ "${char}" != " " ] && [ "${char}" != "${mark}" ]; then
      break
    fi
    line=${line%?}
  done
  case "${line}" in
    ""|\#*)
      return 1
      ;;
  esac
  key=
  rest=${line}
  while [ -n "${rest}" ]; do
    char=${rest%"${rest#?}"}
    if [ "${char}" = " " ] || [ "${char}" = "${mark}" ]; then
      break
    fi
    key=${key}${char}
    rest=${rest#?}
  done
  [ "${key}" = "options" ] || return 1
  [ -n "${rest}" ] || return 1
  while [ -n "${rest}" ]; do
    char=${rest%"${rest#?}"}
    if [ "${char}" != " " ] && [ "${char}" != "${mark}" ]; then
      return 0
    fi
    rest=${rest#?}
  done
  return 1
}

# Linux isspace: space, tab, newline, vertical tab, form feed, carriage
# return, and the 0xA0 byte.
kernel_field_break() {
  case "$1" in
    " "|$'\t'|$'\n'|$'\v'|$'\f'|$'\r'|$'\240')
      return 0
      ;;
  esac
  return 1
}

# systemd-boot converts the entry from UTF-8 to UCS-2 and drops a
# sequence that is invalid, short, non-canonical, or outside the kept
# ranges. A dropped byte would glue the fields around it. Canonical
# bytes in the kept ranges, including the C2 A0 nonbreaking space, are
# unchanged. Return 0 when the conversion would change the bytes.
loader_encoding_changes() {
  local path bytes status b n1 n2
  path=$1
  status=0
  bytes=$(od -An -tu1 -v "${path}") || status=$?
  if [ "${status}" -ne 0 ]; then
    return 0
  fi
  set -- ${bytes}
  while [ $# -gt 0 ]; do
    b=$1
    shift
    if [ "${b}" -lt 128 ]; then
      continue
    fi
    if [ "${b}" -ge 194 ] && [ "${b}" -le 223 ]; then
      if [ $# -lt 1 ]; then
        return 0
      fi
      n1=$1
      shift
      if [ "${n1}" -lt 128 ] || [ "${n1}" -gt 191 ]; then
        return 0
      fi
      continue
    fi
    if [ "${b}" -ge 224 ] && [ "${b}" -le 239 ]; then
      if [ $# -lt 2 ]; then
        return 0
      fi
      n1=$1
      shift
      n2=$1
      shift
      if [ "${n2}" -lt 128 ] || [ "${n2}" -gt 191 ]; then
        return 0
      fi
      if [ "${b}" -eq 224 ]; then
        if [ "${n1}" -lt 160 ] || [ "${n1}" -gt 191 ]; then
          return 0
        fi
      elif [ "${b}" -eq 237 ]; then
        if [ "${n1}" -lt 128 ] || [ "${n1}" -gt 159 ]; then
          return 0
        fi
      else
        if [ "${n1}" -lt 128 ] || [ "${n1}" -gt 191 ]; then
          return 0
        fi
      fi
      continue
    fi
    return 0
  done
  return 1
}

# v259 unquotes only a double quote. v260 unquotes a matching double
# or single quote. bootctl reports the systemd that owns the loader.
# An unknown version keeps single quotes literal, so an inserted token
# cannot become a parameter whose name starts with a quote.
note_loader_quote_mode() {
  local ver text
  if [ "${loader_quote_mode_set:-0}" -eq 1 ]; then
    return 0
  fi
  loader_quote_mode_set=1
  loader_single_quote=0
  ver=${ARCH_SYSTEMD_VERSION-}
  if [ -z "${ver}" ]; then
    text=$(sudo bootctl --version 2>/dev/null || true)
    ver=$(printf '%s\n' "${text}" | awk 'NR == 1 && $1 == "systemd" { print $2; exit }')
  fi
  ver=${ver%%[!0-9]*}
  case "${ver}" in
    ""|*[!0-9]*)
      loader_single_quote=0
      ;;
    *)
      if [ "${ver}" -ge 260 ]; then
        loader_single_quote=1
      else
        loader_single_quote=0
      fi
      ;;
  esac
}

remove_staged_loader() {
  local path
  path=${staged:-}
  staged=
  if [ -n "${path}" ]; then
    sudo rm -f "${path}" || true
  fi
}

# A CR is a line boundary, same as LF. An empty line between CR and LF
# is the CRLF pair and is not a directive. The first options line is
# kept with the bytes around it so an edit does not rewrite the rest.
note_loader_line() {
  local line term
  line=$1
  term=$2
  if [ -z "${line}" ]; then
    if [ "${found}" -eq 1 ]; then
      loader_suffix=${loader_suffix}${term}
    else
      acc=${acc}${term}
    fi
    return
  fi
  if loader_options_directive "${line}"; then
    options_count=$((options_count + 1))
    if [ "${options_count}" -eq 1 ]; then
      loader_prefix=${acc}
      loader_line=${line}
      loader_term=${term}
      found=1
      return
    fi
  fi
  if [ "${found}" -eq 1 ]; then
    loader_suffix=${loader_suffix}${line}${term}
  else
    acc=${acc}${line}${term}
  fi
}

load_loader_entry() {
  local text rest char current body read_status
  # Byte scan. A UTF-8 locale would hide the 0xA0 byte inside U+00A0.
  LC_ALL=C
  export LC_ALL
  body=$(mktemp)
  read_status=0
  sudo cat "${entry}" > "${body}" || read_status=$?
  if [ "${read_status}" -ne 0 ]; then
    rm -f "${body}"
    # classify redirects stdout into the state file. The read error has
    # to reach the caller, and the partial body must not be parsed.
    echo "boot entry unreadable: ${entry}" >&2
    exit 1
  fi
  # Command substitution drops NUL bytes. systemd-boot stops at one,
  # so the entry is rejected before that read.
  if ! cmp -s "${body}" <(tr -d '\000' < "${body}"); then
    rm -f "${body}"
    echo "boot entry contains a NUL: ${entry}" >&2
    exit 1
  fi
  if loader_encoding_changes "${body}"; then
    rm -f "${body}"
    echo "boot entry encoding changes: ${entry}" >&2
    exit 1
  fi
  # Command substitution drops trailing newlines. The sentinel keeps
  # them, and the substitution status stays the cat status. A later
  # successful printf must not hide a short read.
  read_status=0
  text=$(
    cat "${body}"
    status=$?
    printf x
    exit "${status}"
  ) || read_status=$?
  rm -f "${body}"
  if [ "${read_status}" -ne 0 ]; then
    echo "boot entry unreadable: ${entry}" >&2
    exit 1
  fi
  text=${text%x}
  rest=${text}
  current=
  acc=
  found=0
  options_count=0
  loader_prefix=
  loader_line=
  loader_term=
  loader_suffix=
  while [ -n "${rest}" ]; do
    char=${rest%"${rest#?}"}
    rest=${rest#?}
    if [ "${char}" = $'\r' ] || [ "${char}" = $'\n' ]; then
      note_loader_line "${current}" "${char}"
      current=
      continue
    fi
    current=${current}${char}
  done
  note_loader_line "${current}" ""
}

write_loader_line() {
  local line_file new_line line_status live verify_state verify_value
  line_file=$(mktemp)
  printf '%s\n' "${loader_line}" > "${line_file}"
  if [ "${outer_quote}" = '"' ]; then
    sudo sed -i 's/^\([[:blank:]]*options[[:blank:]][[:blank:]]*\)"/\1"console=ttyS0,115200n8 /' "${line_file}"
  elif [ "${outer_quote}" = "'" ]; then
    sudo sed -i "s/^\\([[:blank:]]*options[[:blank:]][[:blank:]]*\\)'/\\1'console=ttyS0,115200n8 /" "${line_file}"
  else
    sudo sed -i 's/^[[:blank:]]*options[[:blank:]][[:blank:]]*/options console=ttyS0,115200n8 /' "${line_file}"
  fi
  line_status=0
  new_line=$(cat "${line_file}") || line_status=$?
  rm -f "${line_file}"
  if [ "${line_status}" -ne 0 ]; then
    echo "boot entry update failed: ${entry}" >&2
    exit 1
  fi
  # A partial write of the live file would truncate the boot entry.
  # The sibling is classified before it replaces the live file.
  staged=$(sudo mktemp "${entry}.XXXXXX")
  trap remove_staged_loader EXIT
  if ! printf '%s%s%s%s' "${loader_prefix}" "${new_line}" "${loader_term}" "${loader_suffix}" | sudo tee "${staged}" >/dev/null; then
    echo "boot entry update failed: ${entry}" >&2
    exit 1
  fi
  live=${entry}
  entry=${staged}
  verify_state=$(mktemp)
  classify_loader_console > "${verify_state}"
  line_status=0
  verify_value=$(cat "${verify_state}") || line_status=$?
  rm -f "${verify_state}"
  entry=${live}
  if [ "${line_status}" -ne 0 ] || [ "${verify_value}" != ok ]; then
    echo "serial console was not added to ${entry}"
    sudo grep '^[[:space:]]*options[[:space:]]' "${entry}" || true
    exit 1
  fi
  sudo mv -f "${staged}" "${entry}"
  staged=
  trap - EXIT
}

classify_loader_console() {
  # systemd-boot strips leading whitespace and still reads the line.
  note_loader_quote_mode
  load_loader_entry
  if [ "${options_count}" -ne 1 ]; then
    echo many
    return
  fi
  options_line=${loader_line}
  # A double-quoted value is one field. The kernel does not see a
  # console token that is inside those quotes. Quotes in a parameter
  # name stay in the name. A backslash is a literal character.
  prepare_loader_cmdline "${options_line}"
  have_console=0
  bad_console=0
  rest=${cmdline}
  token=
  in_quote=0
  while [ -n "${rest}" ]; do
    char=${rest%"${rest#?}"}
    rest=${rest#?}
    if kernel_field_break "${char}"; then
      if [ "${in_quote}" -eq 1 ]; then
        token=${token}${char}
        continue
      fi
      status=0
      note_loader_arg "${token}" || status=$?
      token=
      if [ "${status}" -eq 2 ]; then
        break
      fi
      continue
    fi
    if [ "${char}" = '"' ]; then
      if [ "${in_quote}" -eq 1 ]; then
        in_quote=0
      else
        in_quote=1
      fi
    fi
    token=${token}${char}
  done
  status=0
  note_loader_arg "${token}" || status=$?
  if [ "${bad_console}" -eq 1 ]; then
    echo bad
    return
  fi
  if [ "${have_console}" -eq 1 ]; then
    echo ok
    return
  fi
  echo missing
}

echo "Executing system_arch_pacman.sh..."

case "$(uname -m)" in
  x86_64)
    keyring=archlinux
    hold=""
    ;;
  aarch64|arm64)
    keyring=archlinuxarm
    # The seed built ena for this linux-aarch64 release. A full upgrade
    # replaces /boot/Image with a kernel that has no ena module.
    hold=linux-aarch64
    ;;
  *)
    echo "ERROR: Unsupported architecture: $(uname -m)"
    exit 1
    ;;
esac

sudo pacman-key --init
sudo pacman-key --populate "${keyring}"
if [ -n "${hold}" ]; then
  sudo pacman -Syu --noconfirm --ignore "${hold}"
  # depmod writes modules.dep. The package owns the module files under
  # the release directory, not that generated file.
  kver=""
  while IFS= read -r listed; do
    case "${listed}" in
      /usr/lib/modules/*/*|/lib/modules/*/*)
        one=${listed#/usr/lib/modules/}
        one=${one#/lib/modules/}
        one=${one%%/*}
        if [ -z "${one}" ]; then
          continue
        fi
        if [ -n "${kver}" ] && [ "${kver}" != "${one}" ]; then
          echo "more than one linux-aarch64 module tree" >&2
          exit 1
        fi
        kver=${one}
        ;;
    esac
  done < <(sudo pacman -Qlq "${hold}")
  if [ -z "${kver}" ]; then
    echo "linux-aarch64 module tree missing" >&2
    exit 1
  fi
  if ! sudo modinfo -k "${kver}" ena >/dev/null; then
    echo "ena missing for boot kernel ${kver}" >&2
    exit 1
  fi
else
  sudo pacman -Syu --noconfirm
fi

# The ESP is mounted at /boot with umask 0077. The build user cannot see
# the loader entry, and a skipped edit leaves get-console-output empty.
# The console value has to be its own field on the one options line.
# A copy anywhere else in the file is not that field.
entry="${ARCH_LOADER_ENTRY:-/boot/loader/entries/arch.conf}"
if ! sudo test -f "${entry}"; then
  echo "boot entry missing: ${entry}"
  exit 1
fi
# classify prints its state. Run it in this shell so outer_quote survives.
loader_replaced=0
console_state=$(mktemp)
classify_loader_console > "${console_state}"
case "$(cat "${console_state}")" in
  ok)
    ;;
  missing)
    write_loader_line
    loader_replaced=1
    ;;
  bad)
    rm -f "${console_state}"
    echo "serial console token is not console=ttyS0,115200n8 in ${entry}"
    sudo grep '^[[:space:]]*options[[:space:]]' "${entry}" || true
    exit 1
    ;;
  *)
    rm -f "${console_state}"
    echo "expected one options line in ${entry}"
    exit 1
    ;;
esac
# The sibling was classified before the rename. Reading the live file
# again here would make a short read follow the replace.
if [ "${loader_replaced}" -eq 0 ]; then
  classify_loader_console > "${console_state}"
  if [ "$(cat "${console_state}")" != ok ]; then
    rm -f "${console_state}"
    echo "serial console was not added to ${entry}"
    sudo grep '^[[:space:]]*options[[:space:]]' "${entry}" || true
    exit 1
  fi
fi
rm -f "${console_state}"
# The selected directive may sit after a CR. An LF grep would miss it
# and set -e would fail a valid entry.
printf '%s\n' "${loader_line}"
# The capture wipe clears the machine id. Mask the wizard or the test
# instance stops at the serial prompt and Session Manager never sees it.
sudo systemctl mask systemd-firstboot.service

echo "system_arch_pacman.sh execution completed."
