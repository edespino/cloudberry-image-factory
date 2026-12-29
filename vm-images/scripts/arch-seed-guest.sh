#!/bin/bash
#
# Runs as root on the Amazon Linux helper launched by arch-seed.sh.
# Builds one bootable Arch root on the blank volume named by SEED_VOLUME_ID.
# x86_64 uses the official Arch bootstrap. aarch64 uses the Arch Linux ARM
# generic tarball. Official Arch does not publish aarch64 packages.
#
set -eu

log() {
  printf '%s\n' "$*" >> "${ARCH_SEED_LOG:-/tmp/arch-seed.log}"
  printf '%s\n' "$*" >&2
}

# Release signing key published on https://archlinux.org/download/
# (short id 0x54449A5C). No mailbox address is stored here.
ARCH_RELEASE_FINGERPRINT=3E80CA1A8B89F69CBA57D98A76A5EF9054449A5C
# Package signing key published on https://archlinuxarm.org/about/downloads
ALARM_FINGERPRINT=68B3537F39A313B3E574D06777193F152BDBE6A6
# Kernel release install_arm_ena built ena for. Empty on x86.
ARM_KVER=""

install_helper_tools() {
  log "installing helper tools"
  dnf install -y zstd parted e2fsprogs dosfstools cpio rpm file gzip
  # AL2023 ships gnupg2-minimal, which cannot use a keyserver.
  dnf swap -y gnupg2-minimal gnupg2-full
  if ! command -v dirmngr >/dev/null; then
    log "dirmngr missing after gnupg2-full swap"
    exit 1
  fi
  if [ "${SEED_ARCH}" = "aarch64" ]; then
    dnf install -y bsdtar || dnf install -y libarchive
    command -v bsdtar >/dev/null
  fi
}

# linux-aarch64 ships /boot/Image and an mkinitcpio preset. The preset writes
# /boot/initramfs-linux.img, which is not in the package file list.
select_arm_boot() {
  linux_path=/Image
  initrd_path=/initramfs-linux.img
  if [ ! -f "${root_mnt}/boot/Image" ]; then
    log "kernel missing on the ESP: ${root_mnt}/boot/Image"
    exit 1
  fi
  efi_name=BOOTAA64.EFI
}

require_generated_boot_files() {
  if [ ! -f "${root_mnt}/boot/${linux_path#/}" ] \
    || [ ! -f "${root_mnt}/boot/${initrd_path#/}" ]; then
    log "boot files missing after mkinitcpio (${linux_path} ${initrd_path})"
    exit 1
  fi
}

# First findmnt source for a path. --target can print the same device twice
# when -f is absent, and a bind source can carry a [/path] suffix.
mount_source() {
  local raw="$1"
  raw=${raw%%$'\n'*}
  raw=${raw%%[*}
  printf '%s' "${raw}"
}

# mount --bind of the ext4 root hides the ESP. Bind the ESP mount point
# into the bootstrap and refuse to continue when that mount is a different
# filesystem.
mount_x86_esp() {
  local bootstrap=$1
  local esp_src boot_src
  mkdir -p "${bootstrap}/mnt/boot"
  mount --bind "${root_mnt}/boot" "${bootstrap}/mnt/boot"
  esp_src=$(mount_source "$(findmnt -n -f -o SOURCE --target "${root_mnt}/boot")")
  boot_src=$(mount_source "$(findmnt -n -f -o SOURCE --target "${bootstrap}/mnt/boot")")
  if [ -z "${esp_src}" ] || [ "${esp_src}" != "${boot_src}" ]; then
    log "ESP is not mounted in the bootstrap (${esp_src:-none} vs ${boot_src:-none})"
    exit 1
  fi
}

# Pacman looks up its cache directory in the mount table. The bootstrap is a
# directory on the helper disk until it is bound onto itself.
mount_x86_bootstrap() {
  local bootstrap=$1
  mount --bind "${bootstrap}" "${bootstrap}"
  mount --bind "${root_mnt}" "${bootstrap}/mnt"
  # The root bind does not carry the ESP submount. Bind that mount itself
  # so pacstrap writes the kernel and initramfs onto the ESP.
  mount_x86_esp "${bootstrap}"
  mount --bind /dev "${bootstrap}/dev"
  mount --bind /proc "${bootstrap}/proc"
  mount --bind /sys "${bootstrap}/sys"
}

umount_logged() {
  local target=$1
  shift
  if ! umount "$@" "${target}" >>"${ARCH_SEED_LOG:-/tmp/arch-seed.log}" 2>&1; then
    log "umount failed: ${target}"
    exit 1
  fi
}

# pacman-key and pacstrap -K leave gpg-agent running with the scratch disk
# open. umount then reports "target is busy" even with -R.
release_mount() {
  local target=$1
  local proc pid dest link
  log "releasing holders of ${target}"
  for proc in /proc/[0-9]*; do
    [ -d "${proc}" ] || continue
    pid=${proc#/proc/}
    [ "${pid}" = "$$" ] && continue
    dest=$(readlink "${proc}/cwd" 2>/dev/null || true)
    case "${dest}" in
      "${target}"|"${target}"/*) kill "${pid}" 2>/dev/null || true; continue ;;
    esac
    dest=$(readlink "${proc}/root" 2>/dev/null || true)
    case "${dest}" in
      "${target}"|"${target}"/*) kill "${pid}" 2>/dev/null || true; continue ;;
    esac
    for link in "${proc}/fd"/*; do
      [ -e "${link}" ] || continue
      dest=$(readlink "${link}" 2>/dev/null || true)
      case "${dest}" in
        "${target}"|"${target}"/*)
          kill "${pid}" 2>/dev/null || true
          break
          ;;
      esac
    done
  done
  sync
}

# Detach one mount. -R drops children. If a holder survives, -l detaches
# this view. The scratch disk stays mounted at its own mount point.
umount_disk() {
  local target=$1
  release_mount "${target}"
  if umount -R "${target}" >>"${ARCH_SEED_LOG:-/tmp/arch-seed.log}" 2>&1; then
    return 0
  fi
  log "umount -R failed for ${target}, detaching"
  release_mount "${target}"
  umount_logged "${target}" -l
}

umount_x86_bootstrap() {
  local bootstrap=$1
  umount "${bootstrap}/sys" || true
  umount "${bootstrap}/proc" || true
  umount "${bootstrap}/dev" || true
  umount_disk "${bootstrap}/mnt"
  umount_disk "${bootstrap}"
}

recv_key() {
  fingerprint=$1
  install -d -m 0700 /root/.gnupg
  gpg --batch --keyserver hkps://keyserver.ubuntu.com --recv-keys "${fingerprint}"
  fpr=$(gpg --batch --with-colons --fingerprint "${fingerprint}" | awk -F: '$1 == "fpr" { print $10; exit }')
  if [ "${fpr}" != "${fingerprint}" ]; then
    log "fingerprint mismatch for ${fingerprint}: got ${fpr:-empty}"
    exit 1
  fi
}

install_x86() {
  local index dated base bootstrap
  log "downloading official Arch bootstrap"
  index=$(curl -fsSL "https://geo.mirror.pkgbuild.com/iso/latest/")
  dated=$(printf '%s\n' "${index}" | grep -o 'archlinux-bootstrap-20[0-9][0-9]\.[0-9][0-9]\.[0-9][0-9]-x86_64\.tar\.zst' | head -n 1)
  if [ -z "${dated}" ]; then
    log "dated bootstrap name missing from the mirror index"
    exit 1
  fi
  base="https://geo.mirror.pkgbuild.com/iso/latest"
  curl -fsSL -o /tmp/bootstrap.tar.zst "${base}/${dated}"
  curl -fsSL -o /tmp/bootstrap.tar.zst.sig "${base}/${dated}.sig"
  recv_key "${ARCH_RELEASE_FINGERPRINT}"
  gpg --batch --verify /tmp/bootstrap.tar.zst.sig /tmp/bootstrap.tar.zst
  BOOTSTRAP_NAME="${dated}"
  mkdir -p /tmp/bootstrap
  tar -C /tmp/bootstrap -xaf /tmp/bootstrap.tar.zst
  bootstrap=/tmp/bootstrap/root.x86_64
  [ -d "${bootstrap}" ]
  printf '%s\n' 'Server = https://geo.mirror.pkgbuild.com/$repo/os/$arch' > "${bootstrap}/etc/pacman.d/mirrorlist"
  cp /etc/resolv.conf "${bootstrap}/etc/resolv.conf"
  mount_x86_bootstrap "${bootstrap}"
  log "pacstrap"
  chroot "${bootstrap}" /bin/bash -c 'pacman-key --init && pacman-key --populate archlinux && pacman -Sy --noconfirm arch-install-scripts && pacstrap -K /mnt base linux mkinitcpio systemd openssh sudo cloud-init cloud-guest-utils curl ca-certificates tar kmod' >> /tmp/arch-seed.log 2>&1
  umount_x86_bootstrap "${bootstrap}"
  printf '%s\n' 'Server = https://geo.mirror.pkgbuild.com/$repo/os/$arch' > "${root_mnt}/etc/pacman.d/mirrorlist"
  linux_path=/vmlinuz-linux
  initrd_path=/initramfs-linux.img
  [ -f "${root_mnt}/boot/vmlinuz-linux" ]
  [ -f "${root_mnt}/boot/initramfs-linux.img" ]
  efi_name=BOOTX64.EFI
}

# pacman -Q prints 7.4-4. The modules directory is 7.4.0-4-aarch64-ARCH.
# The headers package owns the build directory, so its parent name is the
# release. An older tarball kernel can sort first and must not win.
select_arm_kver() {
  local modules
  ARM_KVER=""
  for modules in "${root_mnt}/usr/lib/modules/"*/build; do
    [ -d "${modules}" ] || continue
    if [ -n "${ARM_KVER}" ]; then
      log "more than one linux-aarch64 build tree"
      exit 1
    fi
    ARM_KVER=$(basename "$(dirname "${modules}")")
  done
  if [ -z "${ARM_KVER}" ]; then
    log "linux-aarch64 headers missing"
    exit 1
  fi
}

# modinfo has to name the kernel that will boot. On ARM that is ARM_KVER.
# On x86 the image has one linux package. A second tree is the wrong one.
select_boot_kver() {
  local modules
  if [ -n "${ARM_KVER}" ]; then
    kver="${ARM_KVER}"
  else
    kver=""
    for modules in "${root_mnt}/usr/lib/modules"/*; do
      [ -d "${modules}" ] || continue
      if [ -n "${kver}" ]; then
        log "more than one kernel module tree"
        exit 1
      fi
      kver=$(basename "${modules}")
    done
  fi
  if [ -z "${kver}" ] || [ ! -d "${root_mnt}/usr/lib/modules/${kver}" ]; then
    log "kernel module tree missing"
    exit 1
  fi
}

# Arch Linux ARM does not set CONFIG_ENA_ETHERNET. A Graviton guest has
# no network until this out-of-tree driver is installed. uname -r inside
# the chroot is the helper kernel, so the build names the ALARM kernel
# and its headers. The two packages are upgraded together so the headers
# match the kernel the module is built for.
install_arm_ena() {
  local build src
  log "installing linux-aarch64 headers and the pinned ENA driver"
  chroot "${root_mnt}" /bin/bash -c 'pacman -Sy --noconfirm --needed linux-aarch64 linux-aarch64-headers gcc make' >> /tmp/arch-seed.log 2>&1
  select_arm_kver
  build="/usr/lib/modules/${ARM_KVER}/build"
  curl -fsSL -o /tmp/ena.tar.gz "https://github.com/amzn/amzn-drivers/archive/refs/tags/ena_linux_3.0.0.tar.gz"
  printf '%s  %s\n' "0003036caf093e3c871d0bb07a75c5d2611d5f3ead921efa1a68fedaf740c058" /tmp/ena.tar.gz | sha256sum -c -
  rm -rf "${root_mnt}/usr/src/amzn-drivers-ena_linux_3.0.0"
  mkdir -p "${root_mnt}/usr/src"
  tar -C "${root_mnt}/usr/src" -xzf /tmp/ena.tar.gz
  src="/usr/src/amzn-drivers-ena_linux_3.0.0/kernel/linux/ena"
  # Parent polls stay InProgress while make runs, so a stuck compile
  # does not look idle from the outside. Give up here instead.
  timeout 1500 chroot "${root_mnt}" /bin/bash -c "cd '${src}' && make BUILD_KERNEL='${ARM_KVER}' KERNEL_BUILD_DIR='${build}' && make -C '${build}' M='${src}' modules_install" >> /tmp/arch-seed.log 2>&1
  rm -rf "${root_mnt}/usr/src/amzn-drivers-ena_linux_3.0.0"
  if ! chroot "${root_mnt}" modinfo -k "${ARM_KVER}" ena >/dev/null; then
    log "ena module was not installed"
    exit 1
  fi
  remove_arm_build_packages
}

# gcc, make, and the headers are build tools. A removal failure must
# not leave them in the captured image. pacman -Q exits 1 both when a
# package is absent and when the query itself fails. Absence is exactly
# these bytes, including the newline: error: package '<name>' was not
# found. Any other byte is a failed query.
remove_arm_build_packages() {
  local pkg query_err status expected
  query_err=$(mktemp)
  if ! chroot "${root_mnt}" /bin/bash -c 'pacman -Rns --noconfirm gcc make linux-aarch64-headers' >> "${ARCH_SEED_LOG:-/tmp/arch-seed.log}" 2>&1; then
    rm -f "${query_err}"
    log "build packages were not removed"
    exit 1
  fi
  for pkg in gcc make linux-aarch64-headers; do
    status=0
    chroot "${root_mnt}" /usr/bin/env LC_ALL=C pacman -Q "${pkg}" >/dev/null 2>"${query_err}" || status=$?
    if [ "${status}" -eq 0 ]; then
      rm -f "${query_err}"
      log "build package still installed: ${pkg}"
      exit 1
    fi
    # Byte compare, not a line count. A later diagnostic with no
    # trailing newline still leaves extra bytes wc would not count.
    expected=$(mktemp)
    printf "error: package '%s' was not found\n" "${pkg}" > "${expected}"
    if [ "${status}" -ne 1 ] || ! cmp -s "${expected}" "${query_err}"; then
      rm -f "${query_err}" "${expected}"
      log "could not query build package: ${pkg}"
      exit 1
    fi
    rm -f "${expected}"
  done
  rm -f "${query_err}"
}

install_arm() {
  local sha name
  log "downloading Arch Linux ARM generic tarball"
  name=ArchLinuxARM-aarch64-latest.tar.gz
  if ! curl -fsSL -o /tmp/alarm.tar.gz "https://os.archlinuxarm.org/os/${name}"; then
    curl -fsSL -o /tmp/alarm.tar.gz "http://os.archlinuxarm.org/os/${name}"
  fi
  if ! curl -fsSL -o /tmp/alarm.tar.gz.sig "https://os.archlinuxarm.org/os/${name}.sig"; then
    curl -fsSL -o /tmp/alarm.tar.gz.sig "http://os.archlinuxarm.org/os/${name}.sig"
  fi
  recv_key "${ALARM_FINGERPRINT}"
  gpg --batch --verify /tmp/alarm.tar.gz.sig /tmp/alarm.tar.gz
  sha=$(sha256sum /tmp/alarm.tar.gz | awk '{ print $1 }')
  BOOTSTRAP_NAME="${name}@${sha:0:16}"
  log "extracting ${BOOTSTRAP_NAME}"
  bsdtar -xpf /tmp/alarm.tar.gz -C "${root_mnt}" >> /tmp/arch-seed.log 2>&1
  # The tarball's resolv.conf is a symlink to a path that does not exist
  # until systemd-resolved runs. cp follows that link and the guest exits.
  rm -f "${root_mnt}/etc/resolv.conf"
  cp /etc/resolv.conf "${root_mnt}/etc/resolv.conf"
  mount_target
  log "pacman-key and cloud packages"
  chroot "${root_mnt}" /bin/bash -c 'pacman-key --init && pacman-key --populate archlinuxarm && pacman -Sy --noconfirm --needed cloud-init cloud-guest-utils' >> /tmp/arch-seed.log 2>&1
  if chroot "${root_mnt}" id alarm >/dev/null 2>&1; then
    chroot "${root_mnt}" userdel -r alarm
  fi
  if grep -q '^alarm:' "${root_mnt}/etc/shadow"; then
    log "alarm account still present"
    exit 1
  fi
  rm -rf "${root_mnt}/home/alarm"
  install_arm_ena
  select_arm_boot
}

mount_target() {
  mountpoint -q "${root_mnt}/dev" || mount --bind /dev "${root_mnt}/dev"
  mountpoint -q "${root_mnt}/proc" || mount --bind /proc "${root_mnt}/proc"
  mountpoint -q "${root_mnt}/sys" || mount --bind /sys "${root_mnt}/sys"
}

enable_unit() {
  unit=$1
  rel=""
  for candidate in \
    "${root_mnt}/usr/lib/systemd/system/${unit}" \
    "${root_mnt}/lib/systemd/system/${unit}" \
    "${root_mnt}/etc/systemd/system/${unit}"
  do
    if [ -e "${candidate}" ]; then
      rel=${candidate#"${root_mnt}"}
      break
    fi
  done
  if [ -z "${rel}" ]; then
    log "unit ${unit} not installed"
    exit 1
  fi
  mkdir -p "${root_mnt}/etc/systemd/system/multi-user.target.wants"
  ln -sfn "${rel}" "${root_mnt}/etc/systemd/system/multi-user.target.wants/${unit}"
}

# Packer logs in with the temporary EC2 key. cloud-init is what installs
# that key for the default user. The package does not enable its units.
# sshd stays in multi-user.target. Do not order it after cloud-final:
# cloud-final is After=multi-user.target, and that order is a cycle.
# systemd then deletes the sshd start job, so port 22 never opens.
# Packer's handshake attempts cover the wait for the EC2 key.
enable_cloud_init() {
  local unit
  log "enabling cloud-init"
  for unit in cloud-init-local.service cloud-init-network.service cloud-config.service; do
    if [ -e "${root_mnt}/usr/lib/systemd/system/${unit}" ] \
      || [ -e "${root_mnt}/lib/systemd/system/${unit}" ]; then
      enable_unit "${unit}"
    fi
  done
  if [ -e "${root_mnt}/usr/lib/systemd/system/cloud-init-main.service" ] \
    || [ -e "${root_mnt}/lib/systemd/system/cloud-init-main.service" ]; then
    enable_unit cloud-init-main.service
  elif [ -e "${root_mnt}/usr/lib/systemd/system/cloud-init.service" ] \
    || [ -e "${root_mnt}/lib/systemd/system/cloud-init.service" ]; then
    enable_unit cloud-init.service
  else
    log "cloud-init service not installed"
    exit 1
  fi
  enable_unit cloud-final.service
}

configure_common() {
  log "configuring users, boot, cloud-init, SSM"
  mount_target
  chroot "${root_mnt}" useradd -m -G wheel -s /bin/bash arch
  chroot "${root_mnt}" passwd -l arch
  chroot "${root_mnt}" passwd -l root
  printf '%s\n' '%wheel ALL=(ALL) NOPASSWD: ALL' > "${root_mnt}/etc/sudoers.d/00-wheel"
  chmod 0440 "${root_mnt}/etc/sudoers.d/00-wheel"
  mkdir -p "${root_mnt}/etc/ssh/sshd_config.d"
  printf '%s\n' "PasswordAuthentication no" "PermitRootLogin no" > "${root_mnt}/etc/ssh/sshd_config.d/10-seed.conf"
  mkdir -p "${root_mnt}/etc/systemd/network"
  cat > "${root_mnt}/etc/systemd/network/20-wired.network" <<'EOF'
[Match]
Name=en*
Name=eth*

[Network]
DHCP=yes
EOF
  mkdir -p "${root_mnt}/etc/cloud/cloud.cfg.d"
  cat > "${root_mnt}/etc/cloud/cloud.cfg.d/00-ec2.cfg" <<'EOF'
datasource_list: [Ec2, None]
network:
  config: disabled
system_info:
  default_user:
    name: arch
    groups: [wheel]
    sudo: ["ALL=(ALL) NOPASSWD:ALL"]
    lock_passwd: true
    shell: /bin/bash
EOF
  mkdir -p "${root_mnt}/etc/mkinitcpio.conf.d"
  # The x86 kernel ships ena as a module. Arch Linux ARM does not.
  # modules_install places the out-of-tree ko under updates/. The scan
  # also accepts the in-tree path and extra/. mkinitcpio exits when a
  # named module file is absent, so ena is listed only when one exists.
  ec2_modules="nvme nvme-core"
  for ko in \
    "${root_mnt}/usr/lib/modules/"*/kernel/drivers/net/ethernet/amazon/ena/ena.ko \
    "${root_mnt}/usr/lib/modules/"*/kernel/drivers/net/ethernet/amazon/ena/ena.ko.* \
    "${root_mnt}/usr/lib/modules/"*/extra/ena.ko \
    "${root_mnt}/usr/lib/modules/"*/extra/ena.ko.* \
    "${root_mnt}/usr/lib/modules/"*/extra/ena/ena.ko \
    "${root_mnt}/usr/lib/modules/"*/extra/ena/ena.ko.* \
    "${root_mnt}/usr/lib/modules/"*/updates/ena.ko \
    "${root_mnt}/usr/lib/modules/"*/updates/ena.ko.*
  do
    if [ -e "${ko}" ]; then
      ec2_modules="${ec2_modules} ena"
      break
    fi
  done
  cat > "${root_mnt}/etc/mkinitcpio.conf.d/ec2.conf" <<EOF
MODULES=(${ec2_modules})
HOOKS=(base systemd autodetect modconf block filesystems fsck)
EOF
  cat > "${root_mnt}/etc/fstab" <<EOF
UUID=${root_uuid} / ext4 defaults 0 1
UUID=${esp_uuid} /boot vfat defaults,umask=0077 0 2
EOF
  chroot "${root_mnt}" mkinitcpio -P >> /tmp/arch-seed.log 2>&1
  require_generated_boot_files
  chroot "${root_mnt}" bootctl --esp-path=/boot --no-variables install >> /tmp/arch-seed.log 2>&1
  found=$(find "${root_mnt}/boot" -iname "${efi_name}" | head -n 1)
  if [ -z "${found}" ]; then
    log "missing ${efi_name}"
    find "${root_mnt}/boot" >> /tmp/arch-seed.log 2>&1 || true
    exit 1
  fi
  mkdir -p "${root_mnt}/boot/loader/entries"
  cat > "${root_mnt}/boot/loader/loader.conf" <<EOF
default arch.conf
timeout 0
EOF
  cat > "${root_mnt}/boot/loader/entries/arch.conf" <<EOF
title   Arch Linux
linux   ${linux_path}
initrd  ${initrd_path}
options console=ttyS0,115200n8 root=UUID=${root_uuid} rw
EOF
  case "${SEED_ARCH}" in
    x86_64) rpm_url="https://s3.us-west-2.amazonaws.com/amazon-ssm-us-west-2/latest/linux_amd64/amazon-ssm-agent.rpm" ;;
    aarch64) rpm_url="https://s3.us-west-2.amazonaws.com/amazon-ssm-us-west-2/latest/linux_arm64/amazon-ssm-agent.rpm" ;;
  esac
  curl -fsSL -o /tmp/amazon-ssm-agent.rpm "${rpm_url}"
  (
    cd "${root_mnt}" || exit 1
    rpm2cpio /tmp/amazon-ssm-agent.rpm | cpio -idm
    exit $((PIPESTATUS[0] || PIPESTATUS[1]))
  )
  select_boot_kver
  [ -x "${root_mnt}/usr/bin/amazon-ssm-agent" ] || [ -f "${root_mnt}/usr/bin/amazon-ssm-agent" ]
  info=$(file "${root_mnt}/usr/bin/amazon-ssm-agent")
  case "${SEED_ARCH}" in
    x86_64) printf '%s\n' "${info}" | grep -q 'x86-64' ;;
    aarch64) printf '%s\n' "${info}" | grep -q 'aarch64' ;;
  esac
  [ -n "${kver}" ]
  if ! chroot "${root_mnt}" modinfo -k "${kver}" ena >/dev/null; then
    log "ena is not built in and not a module"
    exit 1
  fi
  if ! chroot "${root_mnt}" modinfo -k "${kver}" nvme >/dev/null; then
    log "nvme is not built in and not a module"
    exit 1
  fi
  enable_unit systemd-networkd.service
  enable_unit systemd-resolved.service
  enable_unit sshd.service
  enable_unit amazon-ssm-agent.service
  enable_cloud_init
  # An empty machine-id makes the next boot a first boot. With a serial
  # console, systemd-firstboot then waits for locale, timezone, hostname
  # and a root password, and units after sysinit never start.
  ln -sfn /dev/null "${root_mnt}/etc/systemd/system/systemd-firstboot.service"
  ln -sfn /run/systemd/resolve/stub-resolv.conf "${root_mnt}/etc/resolv.conf"
  rm -f "${root_mnt}"/etc/ssh/ssh_host_*
  rm -rf "${root_mnt}/home/arch/.ssh"
  if [ -d "${root_mnt}/var/lib/amazon/ssm" ]; then
    find "${root_mnt}/var/lib/amazon/ssm" -mindepth 1 -delete
  fi
  if chroot "${root_mnt}" command -v cloud-init >/dev/null 2>&1; then
    chroot "${root_mnt}" cloud-init clean --logs >> /tmp/arch-seed.log 2>&1 || \
      chroot "${root_mnt}" cloud-init clean >> /tmp/arch-seed.log 2>&1 || true
  fi
  : > "${root_mnt}/etc/machine-id"
  log "configured ${BOOTSTRAP_NAME}"
}

umount_target() {
  sync
  umount "${root_mnt}/run" 2>/dev/null || true
  umount "${root_mnt}/sys" 2>/dev/null || true
  umount "${root_mnt}/proc" 2>/dev/null || true
  umount "${root_mnt}/dev" 2>/dev/null || true
  # pacman -Rns leaves gpg-agent holding the root. A plain umount exits 32.
  umount_disk "${root_mnt}/boot"
  umount_disk "${root_mnt}"
}

# SSM runs this file as `gzip -d | bash`. BASH_SOURCE then has no element
# zero, and set -u would abort before the guest starts. Return only when
# bash sourced a real path that is not this process.
if [ -n "${BASH_SOURCE[0]+x}" ] && [ -n "${BASH_SOURCE[0]}" ] \
  && [ "${BASH_SOURCE[0]}" != "$0" ]; then
  return 0
fi

# A failing command often writes only to the log file. Record the line
# before the parent terminates this helper. errtrace makes the trap fire
# inside functions; without it only the top-level command is recorded.
set -o errtrace
trap 'status=$?; printf "guest exit %s line %s\n" "${status}" "${LINENO}" >> "${ARCH_SEED_LOG:-/tmp/arch-seed.log}"; exit "${status}"' ERR

: "${SEED_ARCH:?}"
: "${SEED_VOLUME_ID:?}"

case "${SEED_ARCH}" in
  x86_64|aarch64) ;;
  *)
    log "unsupported SEED_ARCH ${SEED_ARCH}"
    exit 2
    ;;
esac

install_helper_tools

want=$(printf '%s' "${SEED_VOLUME_ID}" | tr -d '-')
disk=""
i=0
while [ "${i}" -lt 30 ]; do
  for sys in /sys/block/nvme*n1; do
    [ -e "${sys}/device/serial" ] || continue
    serial=$(tr -d ' \n' < "${sys}/device/serial")
    if [ "${serial}" = "${want}" ]; then
      disk="/dev/$(basename "${sys}")"
      break
    fi
  done
  [ -n "${disk}" ] && break
  i=$((i + 1))
  sleep 2
done
if [ -z "${disk}" ]; then
  log "volume ${SEED_VOLUME_ID} (serial ${want}) not found"
  lsblk >> "${ARCH_SEED_LOG:-/tmp/arch-seed.log}" 2>&1 || true
  exit 1
fi
log "seed disk ${disk}"

parted -s "${disk}" mklabel gpt
parted -s "${disk}" mkpart ESP fat32 1MiB 513MiB
parted -s "${disk}" set 1 esp on
parted -s "${disk}" mkpart root ext4 513MiB 100%
partprobe "${disk}" || true
esp_dev="${disk}p1"
root_dev="${disk}p2"
i=0
while [ "${i}" -lt 30 ]; do
  if [ -b "${esp_dev}" ] && [ -b "${root_dev}" ]; then
    break
  fi
  i=$((i + 1))
  sleep 1
done
[ -b "${esp_dev}" ] && [ -b "${root_dev}" ]
mkfs.vfat -F 32 -n ESP "${esp_dev}"
mkfs.ext4 -F -L root "${root_dev}"

root_mnt=/mnt/arch-seed
mkdir -p "${root_mnt}"
mount "${root_dev}" "${root_mnt}"
mkdir -p "${root_mnt}/boot"
mount "${esp_dev}" "${root_mnt}/boot"
root_uuid=$(blkid -s UUID -o value "${root_dev}")
esp_uuid=$(blkid -s UUID -o value "${esp_dev}")
[ -n "${root_uuid}" ] && [ -n "${esp_uuid}" ]

if [ "${SEED_ARCH}" = "x86_64" ]; then
  install_x86
else
  install_arm
fi
configure_common
umount_target
printf '%s\n' "${BOOTSTRAP_NAME}" > /tmp/bootstrap-name
printf 'BOOTSTRAP_NAME=%s\n' "${BOOTSTRAP_NAME}"
