from __future__ import annotations

import base64
import gzip
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "vm-images/scripts/arch-seed.sh"
GUEST = REPOSITORY / "vm-images/scripts/arch-seed-guest.sh"


class ArchSeedTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.aws_log = self.root / "aws.log"
        self._write_fake_aws()

    def _write_fake_aws(self) -> None:
        path = self.bin / "aws"
        path.write_text(
            """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_AWS_LOG"], "a") as stream:
    stream.write(json.dumps(args) + "\\n")
operation = args[1] if len(args) > 1 else ""
query = ""
if "--query" in args:
    query = args[args.index("--query") + 1]
if operation == "get-caller-identity":
    print(os.environ.get("FAKE_ACCOUNT", "260369602265"))
elif operation == "describe-subnets":
    print("subnet-0a1b2c3d4e5f60718\\tvpc-0f1e2d3c4b5a69788\\tus-west-2a")
elif operation == "describe-nat-gateways":
    print(os.environ.get("FAKE_NAT_GATEWAYS", "1"))
elif operation == "get-instance-profile":
    print("ami-build-ssm")
elif operation == "describe-security-groups":
    print("sg-0abc1234def567890")
elif operation == "describe-images":
    print("ami-0123456789abcdef0")
elif operation == "run-instances":
    print("i-0123456789abcdef0")
elif operation == "describe-instances":
    print("running")
elif operation == "create-volume":
    print("vol-0123456789abcdef0")
elif operation == "describe-volumes":
    print("attached" if "Attachments" in query else "available")
elif operation == "describe-instance-information":
    print("Online")
elif operation == "send-command":
    comment = ""
    if "--comment" in args:
        comment = args[args.index("--comment") + 1]
    state = os.environ.get("FAKE_AWS_STATE", "")
    if state:
        with open(state, "w") as stream:
            stream.write(comment)
    if comment == "arch-seed-guest-log":
        print("cmd-guest-log")
    else:
        print("cmd-0123456789abcdef0")
elif operation == "get-command-invocation":
    command_id = ""
    if "--command-id" in args:
        command_id = args[args.index("--command-id") + 1]
    if command_id == "cmd-guest-log":
        json.dump({
            "Status": "Success",
            "StandardOutputContent": os.environ.get("FAKE_GUEST_LOG", ""),
            "StandardErrorContent": "",
        }, sys.stdout)
        print()
    else:
        pending = int(os.environ.get("FAKE_GUEST_PENDING", "0"))
        count_path = os.environ.get("FAKE_AWS_STATE", "") + ".guest-polls"
        seen = 0
        if count_path != ".guest-polls" and os.path.exists(count_path):
            seen = int(open(count_path).read() or "0")
        seen += 1
        if count_path != ".guest-polls":
            with open(count_path, "w") as stream:
                stream.write(str(seen))
        status = os.environ.get("FAKE_GUEST_STATUS", "Success")
        if seen <= pending:
            status = "InProgress"
        name = os.environ.get(
            "FAKE_BOOTSTRAP_NAME",
            "archlinux-bootstrap-2026.12.01-x86_64.tar.zst",
        )
        stdout = "BOOTSTRAP_NAME=%s\\n" % name
        stderr = ""
        if status not in ("Success", "InProgress", "Pending", "Delayed"):
            stdout = os.environ.get("FAKE_GUEST_STDOUT", "MKFS_TRANSCRIPT_MARKER\\n")
            stderr = os.environ.get("FAKE_GUEST_STDERR", "GPG_STDERR_MARKER\\n")
        json.dump({
            "Status": status,
            "StandardOutputContent": stdout,
            "StandardErrorContent": stderr,
        }, sys.stdout)
        print()
elif operation == "create-snapshot":
    print("snap-0123456789abcdef0")
elif operation == "describe-snapshots":
    print("completed")
elif operation == "register-image":
    if os.environ.get("FAKE_REGISTER_FAILURE") == "1":
        raise SystemExit(1)
    print("ami-0fedcba9876543210")
elif operation in (
    "attach-volume", "detach-volume", "terminate-instances",
    "delete-volume", "delete-snapshot",
):
    print("ok")
else:
    sys.stderr.write("unhandled aws operation: %s\\n" % operation)
    raise SystemExit(99)
"""
        )
        path.chmod(0o700)

    def _env(self, **extra: str) -> dict[str, str]:
        env = os.environ.copy()
        for key in (
            "AWS_ACCESS_KEY_ID",
            "AWS_SECRET_ACCESS_KEY",
            "AWS_SESSION_TOKEN",
            "AWS_PROFILE",
            "ARCH_SYSTEMD_VERSION",
            "ARCH_CAT_FAIL_AFTER",
            "ARCH_CAT_COUNT_FILE",
        ):
            env.pop(key, None)
        env["PATH"] = str(self.bin) + os.pathsep + env.get("PATH", "")
        env["FAKE_AWS_LOG"] = str(self.aws_log)
        env["FAKE_AWS_STATE"] = str(self.root / "aws-state")
        env["SEED_POLL_SECONDS"] = "0"
        env["SEED_TIMESTAMP"] = "20261227-000000"
        env.update(extra)
        return env

    def _run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(SCRIPT), *args],
            capture_output=True,
            text=True,
            check=False,
            env=self._env(**extra),
        )

    def _calls(self) -> list[list[str]]:
        if not self.aws_log.exists():
            return []
        return [json.loads(line) for line in self.aws_log.read_text().splitlines()]

    def _operations(self) -> list[str]:
        return [call[1] for call in self._calls() if len(call) > 1]

    def test_shell_syntax_is_valid(self) -> None:
        for script in (SCRIPT, GUEST):
            result = subprocess.run(
                ["bash", "-n", str(script)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_bad_arch_exits_before_aws(self) -> None:
        result = self._run("nope")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(self._calls(), [])

    def test_nat_off_exits_before_any_instance(self) -> None:
        result = self._run("x86_64", FAKE_NAT_GATEWAYS="0")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("run-instances", self._operations())
        self.assertNotIn("deregister-image", self._operations())

    def test_helper_filter_follows_the_arch(self) -> None:
        cases = {
            "x86_64": (
                "al2023-ami-2023.*-kernel-6.1-x86_64",
                "t3.large",
            ),
            "aarch64": (
                "al2023-ami-2023.*-kernel-6.1-arm64",
                "t4g.large",
            ),
        }
        for arch, (name_filter, instance_type) in cases.items():
            with self.subTest(arch=arch):
                self.aws_log.unlink(missing_ok=True)
                result = self._run(arch)
                self.assertEqual(
                    result.returncode, 0, result.stdout + result.stderr
                )
                images = [
                    call for call in self._calls() if len(call) > 1 and call[1] == "describe-images"
                ]
                self.assertTrue(images)
                self.assertTrue(
                    any(name_filter in arg for arg in images[0]),
                    images[0],
                )
                launched = [
                    call for call in self._calls() if len(call) > 1 and call[1] == "run-instances"
                ]
                self.assertEqual(launched[0].count(instance_type), 1)
                self.assertNotIn("deregister-image", self._operations())
                self.assertNotIn("delete-snapshot", self._operations())

    def test_guest_failure_prints_the_helper_log_last(self) -> None:
        result = self._run(
            "x86_64",
            FAKE_GUEST_STATUS="Failed",
            FAKE_GUEST_LOG="pacstrap: target not found\nguest exit 1 line 120\n",
            FAKE_GUEST_STDOUT="MKFS_TRANSCRIPT_MARKER\n",
            FAKE_GUEST_STDERR="GPG_STDERR_MARKER\n",
        )
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Guest Failed poll 0", result.stderr)
        self.assertIn("--- guest log ---", result.stderr)
        self.assertIn("pacstrap: target not found", result.stderr)
        self.assertIn("guest exit 1 line 120", result.stderr)
        self.assertIn("--- guest log end ---", result.stderr)
        self.assertIn("MKFS_TRANSCRIPT_MARKER", result.stderr)
        self.assertIn("GPG_STDERR_MARKER", result.stderr)
        self.assertLess(
            result.stderr.index("GPG_STDERR_MARKER"),
            result.stderr.index("--- guest log ---"),
        )
        self.assertEqual(
            result.stderr.strip().splitlines()[-1],
            "Error: guest command Failed",
        )
        self.assertNotIn("deregister-image", self._operations())
        self.assertIn("terminate-instances", self._operations())
        log_fetches = [
            call for call in self._calls()
            if len(call) > 1 and call[1] == "send-command" and "arch-seed-guest-log" in call
        ]
        self.assertEqual(len(log_fetches), 1)

    def test_guest_progress_prints_status_and_a_log_tail(self) -> None:
        result = self._run(
            "x86_64",
            FAKE_GUEST_PENDING="1",
            FAKE_GUEST_LOG="installing helper tools\n",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Guest InProgress poll 0", result.stdout)
        self.assertIn("installing helper tools", result.stderr)
        self.assertIn("Guest Success poll 1", result.stdout)
        self.assertIn("AMI_ID=ami-0fedcba9876543210", result.stdout)

    def test_guest_poll_limit_prints_the_log_and_an_error(self) -> None:
        result = self._run(
            "x86_64",
            SEED_GUEST_POLLS="2",
            FAKE_GUEST_PENDING="9",
            FAKE_GUEST_LOG="still installing\n",
        )
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Guest timed out poll limit 2", result.stderr)
        self.assertIn("still installing", result.stderr)
        self.assertIn("--- guest log ---", result.stderr)
        self.assertEqual(
            result.stderr.strip().splitlines()[-1],
            "Error: guest command timed out",
        )
        self.assertNotIn("AMI_ID=", result.stdout)
        self.assertIn("terminate-instances", self._operations())

    def test_guest_log_tail_keeps_the_final_marker_under_the_ssm_limit(self) -> None:
        script = SCRIPT.read_text()
        start = script.index('command = (')
        quoted = script[start:].split('"', 2)[1]
        self.assertIn("tail -c 20000", quoted)
        marker = "guest exit 1 line 999"
        log = self.root / "long.log"
        body = "".join(("x" * 80) + "\n" for _ in range(399)) + marker + "\n"
        self.assertGreater(len(body), 24000)
        log.write_text(body)
        rendered = (quoted % 400).replace("/tmp/arch-seed.log", str(log))
        capped = subprocess.run(
            ["/bin/bash", "-c", rendered],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(capped.returncode, 0, capped.stderr)
        self.assertIn(marker, capped.stdout)
        self.assertLessEqual(len(capped.stdout.encode()), 20000)
        uncapped = subprocess.run(
            ["/bin/bash", "-c", f'tail -n 400 "{log}"'],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotIn(marker, uncapped.stdout[:24000])

    def test_failed_register_deletes_only_its_snapshot(self) -> None:
        result = self._run("x86_64", FAKE_REGISTER_FAILURE="1")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("deregister-image", self._operations())
        deleted = [
            call for call in self._calls() if len(call) > 1 and call[1] == "delete-snapshot"
        ]
        self.assertEqual(len(deleted), 1)
        self.assertIn("snap-0123456789abcdef0", deleted[0])

    def test_harness_uses_the_arch_ssh_user(self) -> None:
        text = (REPOSITORY / "vm-images/scripts/packer-build-and-test.sh").read_text()
        self.assertIn("arch|arch-arm64)", text)
        self.assertIn('OS_USER="arch"', text)

    def test_templates_launch_the_private_uefi_seed(self) -> None:
        expected = {
            "arch": "archlinux-seed-x86_64-*",
            "arch-arm64": "archlinux-seed-aarch64-*",
        }
        for os_name, seed_filter in expected.items():
            template = (
                REPOSITORY
                / "vm-images/aws/archlinux/build"
                / os_name
                / "main.pkr.hcl"
            ).read_text()
            with self.subTest(os_name=os_name):
                # amazon-ebs rejects boot_mode. The seed registers it.
                self.assertNotIn("boot_mode", template)
                self.assertIn('owners      = ["self"]', template)
                self.assertIn(seed_filter, template)
                self.assertNotIn("user_data_file", template)
                self.assertNotIn("pause_before_ssm", template)
                self.assertIn("user_data = <<-EOT\n    #cloud-config\n    bootcmd:", template)
                self.assertIn("touch /var/lib/cloudberry/dbadmin-ssh-keys.ready", template)
        seed = (REPOSITORY / "vm-images/scripts/arch-seed.sh").read_text()
        self.assertIn("--boot-mode uefi", seed)

    def test_templates_install_the_review_toolchain(self) -> None:
        expected_scripts = [
            "scripts/system_arch_pacman.sh",
            "scripts/system_add_cbdb_build_pacman_dependencies.sh",
            "scripts/system_set_default_locale.sh",
            "../../../../common/scripts/system_config_java21_home.sh",
            "../../../../common/scripts/system_add_maven.sh",
            "../../../../common/scripts/system_add_golang.sh",
            "../../../../common/scripts/system_add_nodejs.sh",
            "../../../../common/scripts/system_add_rust.sh",
            "../../../../common/scripts/system_add_cbdb_xerces_c_build_dependency.sh",
            "../../../../common/scripts/system_adduser_dbadmin.sh",
            "../../../../common/scripts/system_add_dbadmin_ulimits.sh",
            "../../../../common/scripts/system_adduser_dbadmin.sh",
            "../../../../common/scripts/system_add_dbadmin_ulimits.sh",
            "../../../../common/scripts/system_add_yq.sh",
            "../../../../common/scripts/system_add_awscli.sh",
            "../../../../common/scripts/system_set_timezone.sh",
            "../../../../common/scripts/system_config_starship_prompt.sh",
            "../../../../common/scripts/system_add_kernel_configs.sh",
            "../../../../common/scripts/system_add_swap.sh",
            "../../../../common/scripts/dbadmin_configure_environment.sh",
            "../../../../common/scripts/dbadmin_configure_environment.sh",
            "../../../../common/scripts/system_add_motd_manager.sh",
            "../../../../common/scripts/system_add_gh.sh",
            "../../../../common/scripts/system_add_glow.sh",
            "../../../../common/scripts/system_add_goss.sh",
            "../../../../common/scripts/system_add_docker.sh",
            "../../../../common/scripts/system_add_dbadmin_ssh_keygen.sh",
            "../../../../common/scripts/system_prepare_image_capture.sh",
        ]
        sizes = {"arch": 'instance_type = "t3.2xlarge"', "arch-arm64": 'instance_type = "t4g.2xlarge"'}
        root = REPOSITORY / "vm-images/aws/archlinux/build"
        for os_name, instance_type in sizes.items():
            template = (root / os_name / "main.pkr.hcl").read_text()
            scripts = [
                line.split("=", 1)[1].strip().strip('"')
                for line in template.splitlines()
                if line.strip().startswith("script = ")
            ]
            with self.subTest(os_name=os_name):
                self.assertEqual(scripts, expected_scripts)
                self.assertIn(instance_type, template)
                self.assertIn("expect_disconnect = true", template)
                self.assertLess(
                    template.index("scripts/system_arch_pacman.sh"),
                    template.index("expect_disconnect = true"),
                )
                self.assertLess(
                    template.index("expect_disconnect = true"),
                    template.index("scripts/system_add_cbdb_build_pacman_dependencies.sh"),
                )
                self.assertNotIn("system_configure_dnf.sh", template)
                self.assertNotIn("system_disable_selinux.sh", template)
                self.assertNotIn("common/scripts/system_config_java_home.sh", template)
                goss = (root / os_name / "tests/goss.yaml").read_text()
                self.assertIn("common-docker.yaml", goss)
                self.assertIn("common-node.yaml", goss)
                self.assertIn("jdk21-openjdk:", goss)
                self.assertIn("Apache Maven 3.10.3", goss)
                self.assertNotIn("docker-ce:", goss)
        deps = root / "arch/scripts/system_add_cbdb_build_pacman_dependencies.sh"
        arm_deps = root / "arch-arm64/scripts/system_add_cbdb_build_pacman_dependencies.sh"
        locale = root / "arch/scripts/system_set_default_locale.sh"
        arm_locale = root / "arch-arm64/scripts/system_set_default_locale.sh"
        self.assertEqual(deps.read_text(), arm_deps.read_text())
        self.assertEqual(locale.read_text(), arm_locale.read_text())
        dep_text = deps.read_text()
        for package in ("jdk21-openjdk", "liburing", "perl-ipc-run", "inetutils"):
            self.assertIn(package, dep_text)
        self.assertNotIn("libssl-dev", dep_text)
        self.assertNotIn("apt-get", dep_text)
        self.assertNotIn("docker-ce", dep_text)
        self.assertNotIn("github-cli", dep_text)
        java = (REPOSITORY / "vm-images/common/scripts/system_config_java21_home.sh").read_text()
        self.assertLess(java.index("/usr/sbin/alternatives"), java.index("alternatives --install"))
        for name in ("system_add_gh.sh", "system_add_glow.sh", "system_add_docker.sh"):
            text = (REPOSITORY / "vm-images/common/scripts" / name).read_text()
            self.assertIn("arch|archarm)", text)
        swap = (REPOSITORY / "vm-images/common/scripts/system_add_swap.sh").read_text()
        self.assertIn("arch|archarm", swap)
        docker = (REPOSITORY / "vm-images/common/scripts/system_add_docker.sh").read_text()
        arch_docker = docker.split("arch|archarm)", 1)[1].split("*)", 1)[0]
        self.assertIn("pacman -S --noconfirm --needed docker\n", arch_docker)
        self.assertNotIn("apt-get", arch_docker)
        self.assertLess(
            docker.index("sudo mkdir -p /etc/docker\n"),
            docker.index("sudo tee /etc/docker/daemon.json"),
        )
        ulimits = (REPOSITORY / "vm-images/common/scripts/system_add_dbadmin_ulimits.sh").read_text()
        self.assertLess(
            ulimits.index("sudo mkdir -p /etc/security/limits.d\n"),
            ulimits.index('sudo tee "/etc/security/limits.d/'),
        )
        kernel = (REPOSITORY / "vm-images/common/scripts/system_add_kernel_configs.sh").read_text()
        self.assertLess(
            kernel.index("/proc/sys/vm/zone_reclaim_mode"),
            kernel.index("sysctl -p /etc/sysctl.d/90-db-sysctl.conf"),
        )
        motd = (REPOSITORY / "vm-images/common/scripts/system_add_motd_manager.sh").read_text()
        self.assertLess(motd.index("hostname -I"), motd.index("ip -4 -o addr show scope global"))
        self.assertLess(motd.index("command -v dpkg"), motd.index("command -v pacman"))
        self.assertIn("pacman -Qq", motd)

    def _executable(self, name: str, text: str) -> None:
        path = self.bin / name
        path.write_text(text)
        path.chmod(0o700)

    def _guest(self, body: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = self._env(**extra)
        env["ARCH_SEED_LOG"] = str(self.root / "guest.log")
        return subprocess.run(
            ["/bin/bash", "-c", f'source "{GUEST}"\n{body}'],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )

    def test_executed_guest_records_the_failing_line(self) -> None:
        env = self._env(
            SEED_ARCH="x86_64",
            SEED_VOLUME_ID="vol-0123456789abcdef0",
        )
        env["ARCH_SEED_LOG"] = str(self.root / "guest.log")
        env["PATH"] = str(self.bin)
        result = subprocess.run(
            ["/bin/bash", str(GUEST)],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("installing helper tools", result.stderr)
        log = (self.root / "guest.log").read_text()
        self.assertIn("installing helper tools", log)
        self.assertIn("guest exit ", log)

    def test_helper_swaps_minimal_gnupg_for_full(self) -> None:
        dnf_log = self.root / "dnf.log"
        self._executable(
            "dnf",
            "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$DNF_LOG\"\nexit 0\n",
        )
        self._executable("dirmngr", "#!/bin/sh\nexit 0\n")
        result = self._guest(
            "install_helper_tools",
            SEED_ARCH="x86_64",
            DNF_LOG=str(dnf_log),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lines = dnf_log.read_text().splitlines()
        self.assertIn("swap -y gnupg2-minimal gnupg2-full", lines)
        self.assertFalse(any("install" in line and " gnupg2" in line for line in lines))
        self.assertNotIn("pacman -Ql", GUEST.read_text())

    def test_helper_refuses_when_dirmngr_is_missing(self) -> None:
        dnf_log = self.root / "dnf.log"
        self._executable(
            "dnf",
            "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$DNF_LOG\"\nexit 0\n",
        )
        result = self._guest(
            "install_helper_tools",
            SEED_ARCH="x86_64",
            DNF_LOG=str(dnf_log),
            PATH=str(self.bin),
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "dirmngr missing after gnupg2-full swap",
            (self.root / "guest.log").read_text(),
        )

    def test_stdin_launch_reaches_the_helper(self) -> None:
        dnf_log = self.root / "dnf.log"
        self._executable(
            "dnf",
            "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$DNF_LOG\"\nexit 0\n",
        )
        payload = base64.b64encode(gzip.compress(GUEST.read_bytes())).decode("ascii")
        for arch in ("x86_64", "aarch64"):
            with self.subTest(arch=arch):
                dnf_log.write_text("")
                (self.root / "guest.log").write_text("")
                env = self._env(
                    SEED_ARCH=arch,
                    SEED_VOLUME_ID="vol-0123456789abcdef0",
                    DNF_LOG=str(dnf_log),
                    PATH=str(self.bin),
                )
                env["ARCH_SEED_LOG"] = str(self.root / "guest.log")
                command = (
                    "export SEED_VOLUME_ID='vol-0123456789abcdef0'\n"
                    "export SEED_ARCH='%s'\n"
                    "printf '%%s' '%s' | /usr/bin/base64 -d | /usr/bin/gzip -d | /bin/bash\n"
                ) % (arch, payload)
                result = subprocess.run(
                    ["/bin/bash", "-c", command],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=env,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("unbound variable", result.stderr)
                self.assertIn("swap -y gnupg2-minimal gnupg2-full", dnf_log.read_text())
                self.assertIn(
                    "dirmngr missing after gnupg2-full swap",
                    (self.root / "guest.log").read_text(),
                )

    def _mount_fakes(self) -> None:
        self._executable(
            "mount",
            "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$MOUNT_LOG\"\nexit 0\n",
        )
        self._executable(
            "umount",
            "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$MOUNT_LOG\"\nexit 0\n",
        )
        self._executable(
            "findmnt",
            """#!/bin/sh
target=
while [ $# -gt 0 ]; do target=$1; shift; done
device=/dev/nvme0n1p1
case "$target" in
  */mnt/boot)
    if [ "$ESP_MODE" = different ]; then
      device=/dev/other
    fi
    ;;
esac
if [ "$ESP_MODE" = duplicate ]; then
  case "$target" in
    */mnt/boot) printf '%s\\n' "$device" ;;
    *) printf '%s\\n' "$device" "$device" ;;
  esac
  exit 0
fi
printf '%s\\n' "$device"
""",
        )

    def test_boot_entry_sets_the_serial_console(self) -> None:
        guest = GUEST.read_text()
        self.assertIn("console=ttyS0,115200n8 root=UUID=${root_uuid} rw", guest)
        for os_name in ("arch", "arch-arm64"):
            script = (
                REPOSITORY
                / "vm-images/aws/archlinux/build"
                / os_name
                / "scripts/system_arch_pacman.sh"
            ).read_text()
            with self.subTest(os_name=os_name):
                self.assertIn("console=ttyS0,115200n8", script)
                self.assertIn("classify_loader_console", script)
                self.assertIn("^[[:space:]]*options[[:space:]]", script)
                self.assertIn('sudo mktemp "${entry}.XXXXXX"', script)
                self.assertIn('sudo mv -f "${staged}" "${entry}"', script)
                write_body = script.split("write_loader_line()", 1)[1].split(
                    "\nclassify_loader_console()", 1
                )[0]
                self.assertLess(
                    write_body.index("classify_loader_console"),
                    write_body.index('sudo mv -f "${staged}" "${entry}"'),
                )
                self.assertNotIn("${entry}.tmp", script)
                self.assertNotIn('| sudo tee "${entry}"', script)
                self.assertIn("/boot/loader/entries/arch.conf", script)
                self.assertIn('sudo test -f "${entry}"', script)
                self.assertIn("serial console was not added", script)
                self.assertIn("serial console token is not", script)
                self.assertIn("systemctl mask systemd-firstboot.service", script)
                self.assertNotIn('[ -f "${entry}" ]', script)
                self.assertNotIn("grep -q 'console=ttyS0'", script)
        self.assertIn(
            'ln -sfn /dev/null "${root_mnt}/etc/systemd/system/systemd-firstboot.service"',
            guest,
        )

    def test_serial_console_is_an_options_field(self) -> None:
        # sed -i with no backup suffix is GNU sed. The Arch guest has
        # GNU sed. Ubuntu CI does too. Homebrew GNU sed is used when
        # that file exists. A BSD sed, including /usr/bin/sed on macOS,
        # needs an empty -i suffix or the substitute is unterminated.
        homebrew_sed = Path("/opt/homebrew/opt/gnu-sed/libexec/gnubin/sed")
        gsed = str(homebrew_sed) if homebrew_sed.is_file() else "sed"
        self._executable(
            "sudo",
            "\n".join(
                [
                    "#!/bin/sh",
                    'cmd=$1',
                    "shift",
                    'case "$cmd" in',
                    "  systemctl|pacman-key)",
                    "    exit 0",
                    "    ;;",
                    "  pacman)",
                    '    case "$1" in',
                    "      -Qlq)",
                    "        printf '%s\\n' '/usr/lib/modules/7.4.0-4-aarch64-ARCH/kernel/drivers/net/ethernet/amazon/ena/ena.ko'",
                    "        ;;",
                    "    esac",
                    "    exit 0",
                    "    ;;",
                    "  modinfo)",
                    "    exit 0",
                    "    ;;",
                    "  sed)",
                    f'    bin="${{ARCH_FIXTURE_SED:-{gsed}}}"',
                    '    if "$bin" --version >/dev/null 2>&1; then',
                    '      exec "$bin" "$@"',
                    "    fi",
                    '    if [ "$1" = "-i" ]; then',
                    "      shift",
                    """      exec "$bin" -i '' "$@" """,
                    "    fi",
                    '    exec "$bin" "$@"',
                    "    ;;",
                    "  cat)",
                    '    if [ "${ARCH_CAT_STATUS:-0}" != 0 ]; then',
                    '      printf "%s" "${ARCH_CAT_BODY:-}"',
                    '      exit "${ARCH_CAT_STATUS}"',
                    "    fi",
                    '    if [ -n "${ARCH_CAT_FAIL_AFTER:-}" ]; then',
                    "      n=0",
                    '      if [ -f "${ARCH_CAT_COUNT_FILE:-}" ]; then',
                    '        n=$(cat "${ARCH_CAT_COUNT_FILE}")',
                    "      fi",
                    "      n=$((n + 1))",
                    '      if [ -n "${ARCH_CAT_COUNT_FILE:-}" ]; then',
                    "        printf '%s' \"$n\" > \"${ARCH_CAT_COUNT_FILE}\"",
                    "      fi",
                    '      if [ "$n" -gt "${ARCH_CAT_FAIL_AFTER}" ]; then',
                    "        exit 1",
                    "      fi",
                    "    fi",
                    '    exec /bin/cat "$@"',
                    "    ;;",
                    "  *)",
                    '    exec "$cmd" "$@"',
                    "    ;;",
                    "esac",
                    "",
                ]
            ),
        )
        self._executable("uname", "#!/bin/sh\nprintf '%s\\n' x86_64\n")
        self._executable(
            "cat",
            "\n".join(
                [
                    "#!/bin/sh",
                    'if [ "${ARCH_BODY_CAT_STATUS:-0}" != 0 ]; then',
                    '  printf "%s" "${ARCH_BODY_CAT_BODY:-}"',
                    '  exit "${ARCH_BODY_CAT_STATUS}"',
                    "fi",
                    'exec /bin/cat "$@"',
                    "",
                ]
            ),
        )
        token = "console=ttyS0,115200n8"
        scripts = {
            "arch": REPOSITORY / "vm-images/aws/archlinux/build/arch/scripts/system_arch_pacman.sh",
            "arch-arm64": REPOSITORY / "vm-images/aws/archlinux/build/arch-arm64/scripts/system_arch_pacman.sh",
        }
        for os_name, script in scripts.items():
            with self.subTest(os_name=os_name, case="added"):
                entry = self.root / f"{os_name}-added.conf"
                entry.write_text("# console=ttyS0,115200n8\noptions root=UUID=abc rw\n")
                added = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(added.returncode, 0, added.stdout + added.stderr)
                options = next(
                    line for line in entry.read_text().splitlines() if line.startswith("options ")
                )
                self.assertTrue(options.split()[1] == token, options)
                self.assertIn("root=UUID=abc", options.split())
            with self.subTest(os_name=os_name, case="kept"):
                entry = self.root / f"{os_name}-kept.conf"
                original = f"options root=UUID=abc {token} rw\n"
                entry.write_text(original)
                kept = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(kept.returncode, 0, kept.stdout + kept.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="bad"):
                entry = self.root / f"{os_name}-bad.conf"
                original = "options root=UUID=abc console=ttyS0,9600n8 rw\n"
                entry.write_text(original)
                bad = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(bad.returncode, 0)
                self.assertIn("serial console token is not", bad.stdout + bad.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="embedded"):
                entry = self.root / f"{os_name}-embedded.conf"
                original = "options root=UUID=abc myconsole=ttyS0,115200n8 rw\n"
                entry.write_text(original)
                embedded = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(embedded.returncode, 0, embedded.stdout + embedded.stderr)
                fields = next(
                    line for line in entry.read_text().splitlines() if line.startswith("options ")
                ).split()
                self.assertEqual(fields[1], token)
                self.assertIn("myconsole=ttyS0,115200n8", fields)
            with self.subTest(os_name=os_name, case="two"):
                entry = self.root / f"{os_name}-two.conf"
                entry.write_text("options root=UUID=abc rw\noptions root=UUID=abc rw\n")
                two = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(two.returncode, 0)
                self.assertIn("expected one options line", two.stdout + two.stderr)
            with self.subTest(os_name=os_name, case="tab-kept"):
                entry = self.root / f"{os_name}-tab-kept.conf"
                original = "options root=UUID=abc\tconsole=ttyS0,115200n8 rw\n"
                entry.write_text(original)
                kept_tab = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(kept_tab.returncode, 0, kept_tab.stdout + kept_tab.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="tab-bad"):
                entry = self.root / f"{os_name}-tab-bad.conf"
                original = "options root=UUID=abc\tconsole=ttyS0,9600n8 rw\n"
                entry.write_text(original)
                bad_tab = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(bad_tab.returncode, 0)
                self.assertIn("serial console token is not", bad_tab.stdout + bad_tab.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="tab-second"):
                entry = self.root / f"{os_name}-tab-second.conf"
                original = "options root=UUID=abc rw\noptions\troot=UUID=abc rw\n"
                entry.write_text(original)
                second = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(second.returncode, 0)
                self.assertIn("expected one options line", second.stdout + second.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="tab-added"):
                entry = self.root / f"{os_name}-tab-added.conf"
                entry.write_text("options\troot=UUID=abc rw\n")
                added_tab = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(added_tab.returncode, 0, added_tab.stdout + added_tab.stderr)
                fields = entry.read_text().split()
                self.assertEqual(fields[1], token)
            with self.subTest(os_name=os_name, case="indented-second"):
                entry = self.root / f"{os_name}-indented-second.conf"
                original = "options root=UUID=abc console=ttyS0,115200n8 rw\n\toptions root=UUID=abc console=ttyS0,9600n8 rw\n"
                entry.write_text(original)
                indented = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(indented.returncode, 0)
                self.assertIn("expected one options line", indented.stdout + indented.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="indented-kept"):
                entry = self.root / f"{os_name}-indented-kept.conf"
                original = "\toptions root=UUID=abc console=ttyS0,115200n8 rw\n"
                entry.write_text(original)
                kept_indent = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(kept_indent.returncode, 0, kept_indent.stdout + kept_indent.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="quoted"):
                entry = self.root / f"{os_name}-quoted.conf"
                entry.write_text('options root=UUID=abc example="text console=ttyS0,115200n8 more" rw\n')
                quoted = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(quoted.returncode, 0, quoted.stdout + quoted.stderr)
                fields = next(
                    line for line in entry.read_text().splitlines() if line.startswith("options ")
                ).split()
                self.assertEqual(fields[1], token)
                self.assertIn('example="text console=ttyS0,115200n8 more"', entry.read_text())
            with self.subTest(os_name=os_name, case="backslash-added"):
                entry = self.root / f"{os_name}-backslash-added.conf"
                entry.write_text("options rw \\console=ttyS0,115200n8\n")
                backslash = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(backslash.returncode, 0, backslash.stdout + backslash.stderr)
                fields = entry.read_text().split()
                self.assertEqual(fields[1], token)
                self.assertIn("\\console=ttyS0,115200n8", fields)
            with self.subTest(os_name=os_name, case="backslash-bad"):
                entry = self.root / f"{os_name}-backslash-bad.conf"
                original = "options rw example=x\\ console=ttyS0,9600n8\n"
                entry.write_text(original)
                backslash_bad = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(backslash_bad.returncode, 0)
                self.assertIn("serial console token is not", backslash_bad.stdout + backslash_bad.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="quote-name"):
                entry = self.root / f"{os_name}-quote-name.conf"
                entry.write_text('options rw con"sole"=ttyS0,115200n8\n')
                quote_name = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(quote_name.returncode, 0, quote_name.stdout + quote_name.stderr)
                text = entry.read_text()
                self.assertIn('con"sole"=ttyS0,115200n8', text)
                self.assertEqual(text.split()[1], token)
            with self.subTest(os_name=os_name, case="quoted-value"):
                entry = self.root / f"{os_name}-quoted-value.conf"
                original = 'options rw console="ttyS0,115200n8"\n'
                entry.write_text(original)
                quoted_value = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(quoted_value.returncode, 0, quoted_value.stdout + quoted_value.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="quoted-arg"):
                entry = self.root / f"{os_name}-quoted-arg.conf"
                original = 'options rw "console=ttyS0,115200n8"\n'
                entry.write_text(original)
                quoted_arg = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(quoted_arg.returncode, 0, quoted_arg.stdout + quoted_arg.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="quoted-bad"):
                entry = self.root / f"{os_name}-quoted-bad.conf"
                original = 'options rw console="ttyS0,9600n8"\n'
                entry.write_text(original)
                quoted_bad = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(quoted_bad.returncode, 0)
                self.assertIn("serial console token is not", quoted_bad.stdout + quoted_bad.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="dash-added"):
                entry = self.root / f"{os_name}-dash-added.conf"
                entry.write_text("options root=UUID=abc rw -- console=ttyS0,115200n8\n")
                dash_added = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(dash_added.returncode, 0, dash_added.stdout + dash_added.stderr)
                text = entry.read_text()
                self.assertLess(text.index(" " + token + " "), text.index(" -- "))
                self.assertIn("-- console=ttyS0,115200n8", text)
            with self.subTest(os_name=os_name, case="dash-kept"):
                entry = self.root / f"{os_name}-dash-kept.conf"
                original = "options console=ttyS0,115200n8 rw -- console=ttyS0,9600n8\n"
                entry.write_text(original)
                dash_kept = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(dash_kept.returncode, 0, dash_kept.stdout + dash_kept.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="dash-bad"):
                entry = self.root / f"{os_name}-dash-bad.conf"
                original = "options console=ttyS0,9600n8 rw -- console=ttyS0,115200n8\n"
                entry.write_text(original)
                dash_bad = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(dash_bad.returncode, 0)
                self.assertIn("serial console token is not", dash_bad.stdout + dash_bad.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="quoted-line-kept"):
                entry = self.root / f"{os_name}-quoted-line-kept.conf"
                original = 'options "root=UUID=abc rw console=ttyS0,115200n8"\n'
                entry.write_text(original)
                quoted_line = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(quoted_line.returncode, 0, quoted_line.stdout + quoted_line.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="quoted-line-trim"):
                entry = self.root / f"{os_name}-quoted-line-trim.conf"
                original = 'options "root=UUID=abc rw console=ttyS0,115200n8"   \n'
                entry.write_text(original)
                quoted_trim = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(quoted_trim.returncode, 0, quoted_trim.stdout + quoted_trim.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="quoted-line-bad"):
                entry = self.root / f"{os_name}-quoted-line-bad.conf"
                original = 'options "root=UUID=abc rw console=ttyS0,9600n8"\n'
                entry.write_text(original)
                quoted_bad_line = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(quoted_bad_line.returncode, 0)
                self.assertIn("serial console token is not", quoted_bad_line.stdout + quoted_bad_line.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="quoted-line-added"):
                entry = self.root / f"{os_name}-quoted-line-added.conf"
                entry.write_text('options "root=UUID=abc rw"\n')
                quoted_added = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(quoted_added.returncode, 0, quoted_added.stdout + quoted_added.stderr)
                self.assertEqual(
                    entry.read_text(),
                    'options "console=ttyS0,115200n8 root=UUID=abc rw"\n',
                )
            with self.subTest(os_name=os_name, case="quoted-line-indent"):
                entry = self.root / f"{os_name}-quoted-line-indent.conf"
                entry.write_text('\toptions "root=UUID=abc rw"\n')
                quoted_indent = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(quoted_indent.returncode, 0, quoted_indent.stdout + quoted_indent.stderr)
                self.assertEqual(
                    entry.read_text(),
                    '\toptions "console=ttyS0,115200n8 root=UUID=abc rw"\n',
                )
            with self.subTest(os_name=os_name, case="crlf-bad"):
                entry = self.root / f"{os_name}-crlf-bad.conf"
                original = b'options "root=UUID=abc rw console=ttyS0,9600n8"\r\n'
                entry.write_bytes(original)
                crlf_bad = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(crlf_bad.returncode, 0)
                self.assertIn("serial console token is not", crlf_bad.stdout + crlf_bad.stderr)
                self.assertEqual(entry.read_bytes(), original)
            with self.subTest(os_name=os_name, case="crlf-added"):
                entry = self.root / f"{os_name}-crlf-added.conf"
                entry.write_bytes(b'options "root=UUID=abc rw"\r\n')
                crlf_added = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(crlf_added.returncode, 0, crlf_added.stdout + crlf_added.stderr)
                self.assertEqual(
                    entry.read_bytes(),
                    b'options "console=ttyS0,115200n8 root=UUID=abc rw"\r\n',
                )
            with self.subTest(os_name=os_name, case="cr-two-options"):
                entry = self.root / f"{os_name}-cr-two-options.conf"
                original = b"options console=ttyS0,115200n8\roptions console=ttyS0,9600n8\n"
                entry.write_bytes(original)
                cr_two = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(cr_two.returncode, 0)
                self.assertIn("expected one options line", cr_two.stdout + cr_two.stderr)
                self.assertEqual(entry.read_bytes(), original)
            with self.subTest(os_name=os_name, case="cr-title"):
                entry = self.root / f"{os_name}-cr-title.conf"
                original = b"title Arch Linux\roptions console=ttyS0,115200n8\n"
                entry.write_bytes(original)
                cr_title = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(cr_title.returncode, 0, cr_title.stdout + cr_title.stderr)
                self.assertEqual(entry.read_bytes(), original)
            with self.subTest(os_name=os_name, case="cr-title-added"):
                entry = self.root / f"{os_name}-cr-title-added.conf"
                entry.write_bytes(b"title Arch Linux\roptions root=UUID=abc rw\n")
                cr_added = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(cr_added.returncode, 0, cr_added.stdout + cr_added.stderr)
                self.assertEqual(
                    entry.read_bytes(),
                    b"title Arch Linux\roptions console=ttyS0,115200n8 root=UUID=abc rw\n",
                )
            with self.subTest(os_name=os_name, case="vtab-not-directive"):
                entry = self.root / f"{os_name}-vtab-not-directive.conf"
                original = b"options\vroot=UUID=abc rw console=ttyS0,115200n8\n"
                entry.write_bytes(original)
                vtab_key = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(vtab_key.returncode, 0)
                self.assertIn("expected one options line", vtab_key.stdout + vtab_key.stderr)
                self.assertEqual(entry.read_bytes(), original)
            with self.subTest(os_name=os_name, case="blank-options"):
                entry = self.root / f"{os_name}-blank-options.conf"
                original = b"options console=ttyS0,115200n8\r\toptions \t\n"
                entry.write_bytes(original)
                blank_options = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(blank_options.returncode, 0, blank_options.stdout + blank_options.stderr)
                self.assertEqual(entry.read_bytes(), original)
            with self.subTest(os_name=os_name, case="vtab-conflict"):
                entry = self.root / f"{os_name}-vtab-conflict.conf"
                original = b"options console=ttyS0,115200n8 rw\vconsole=ttyS0,9600n8\n"
                entry.write_bytes(original)
                vtab_bad = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(vtab_bad.returncode, 0)
                self.assertIn("serial console token is not", vtab_bad.stdout + vtab_bad.stderr)
                self.assertEqual(entry.read_bytes(), original)
            with self.subTest(os_name=os_name, case="formfeed-conflict"):
                entry = self.root / f"{os_name}-formfeed-conflict.conf"
                original = b"options console=ttyS0,115200n8 rw\fconsole=ttyS0,9600n8\n"
                entry.write_bytes(original)
                form_bad = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(form_bad.returncode, 0)
                self.assertIn("serial console token is not", form_bad.stdout + form_bad.stderr)
                self.assertEqual(entry.read_bytes(), original)
            with self.subTest(os_name=os_name, case="formfeed-after-dash"):
                entry = self.root / f"{os_name}-formfeed-after-dash.conf"
                entry.write_bytes(b"options rw --\fconsole=ttyS0,115200n8\n")
                form_dash = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(form_dash.returncode, 0, form_dash.stdout + form_dash.stderr)
                self.assertEqual(
                    entry.read_bytes(),
                    b"options console=ttyS0,115200n8 rw --\fconsole=ttyS0,115200n8\n",
                )
            with self.subTest(os_name=os_name, case="cat-fail-partial"):
                entry = self.root / f"{os_name}-cat-fail-partial.conf"
                original = b"options console=ttyS0,115200n8 rw\n"
                entry.write_bytes(original)
                failed = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(
                        ARCH_LOADER_ENTRY=str(entry),
                        ARCH_CAT_STATUS="1",
                        ARCH_CAT_BODY="options root=UUID=abc rw",
                    ),
                )
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn("boot entry unreadable", failed.stdout + failed.stderr)
                self.assertEqual(entry.read_bytes(), original)
            with self.subTest(os_name=os_name, case="cat-fail-console"):
                entry = self.root / f"{os_name}-cat-fail-console.conf"
                original = b"options root=UUID=abc rw\n"
                entry.write_bytes(original)
                failed = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(
                        ARCH_LOADER_ENTRY=str(entry),
                        ARCH_CAT_STATUS="1",
                        ARCH_CAT_BODY="options console=ttyS0,115200n8 rw",
                    ),
                )
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn("boot entry unreadable", failed.stdout + failed.stderr)
                self.assertNotIn("execution completed", failed.stdout)
                self.assertEqual(entry.read_bytes(), original)
            with self.subTest(os_name=os_name, case="body-cat-fail"):
                entry = self.root / f"{os_name}-body-cat-fail.conf"
                original = (
                    b"title Arch Linux\nlinux /Image\ninitrd /initramfs-linux.img\n"
                    b"options root=UUID=abc rw\n"
                )
                entry.write_bytes(original)
                failed = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(
                        ARCH_LOADER_ENTRY=str(entry),
                        ARCH_BODY_CAT_STATUS="1",
                        ARCH_BODY_CAT_BODY="options root=UUID=abc rw\n",
                    ),
                )
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn("boot entry unreadable", failed.stdout + failed.stderr)
                self.assertNotIn("execution completed", failed.stdout)
                self.assertEqual(entry.read_bytes(), original)
            with self.subTest(os_name=os_name, case="nbsp-conflict"):
                entry = self.root / f"{os_name}-nbsp-conflict.conf"
                original = b"options root=UUID=abc rw example=x\xc2\xa0console=ttyS0,9600n8\n"
                entry.write_bytes(original)
                nbsp_bad = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(nbsp_bad.returncode, 0)
                self.assertIn("serial console token is not", nbsp_bad.stdout + nbsp_bad.stderr)
                self.assertEqual(entry.read_bytes(), original)
            with self.subTest(os_name=os_name, case="nbsp-kept"):
                entry = self.root / f"{os_name}-nbsp-kept.conf"
                original = b"options root=UUID=abc rw\xc2\xa0console=ttyS0,115200n8\n"
                entry.write_bytes(original)
                nbsp_kept = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(nbsp_kept.returncode, 0, nbsp_kept.stdout + nbsp_kept.stderr)
                self.assertEqual(entry.read_bytes(), original)
            with self.subTest(os_name=os_name, case="nul-rejected"):
                entry = self.root / f"{os_name}-nul-rejected.conf"
                original = (
                    b"title Arch Linux\nlinux /Image\ninitrd /initramfs-linux.img\n"
                    b"options root=UUID=abc rw\0 console=ttyS0,115200n8\n"
                )
                entry.write_bytes(original)
                nulled = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(nulled.returncode, 0)
                self.assertIn("contains a NUL", nulled.stdout + nulled.stderr)
                self.assertNotIn("execution completed", nulled.stdout)
                self.assertEqual(entry.read_bytes(), original)
            with self.subTest(os_name=os_name, case="quoted-two-spaces"):
                entry = self.root / f"{os_name}-quoted-two-spaces.conf"
                entry.write_text('options  "root=UUID=abc rw"\n')
                two_spaces = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(two_spaces.returncode, 0, two_spaces.stdout + two_spaces.stderr)
                self.assertEqual(
                    entry.read_text(),
                    'options  "console=ttyS0,115200n8 root=UUID=abc rw"\n',
                )
            with self.subTest(os_name=os_name, case="quoted-space-tab"):
                entry = self.root / f"{os_name}-quoted-space-tab.conf"
                entry.write_text('options \t"root=UUID=abc rw"\n')
                space_tab = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(space_tab.returncode, 0, space_tab.stdout + space_tab.stderr)
                self.assertEqual(
                    entry.read_text(),
                    'options \t"console=ttyS0,115200n8 root=UUID=abc rw"\n',
                )
            with self.subTest(os_name=os_name, case="single-kept"):
                entry = self.root / f"{os_name}-single-kept.conf"
                original = "options 'root=UUID=abc rw console=ttyS0,115200n8'\n"
                entry.write_text(original)
                single_kept = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(
                        ARCH_LOADER_ENTRY=str(entry),
                        ARCH_SYSTEMD_VERSION="260",
                    ),
                )
                self.assertEqual(single_kept.returncode, 0, single_kept.stdout + single_kept.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="single-bad"):
                entry = self.root / f"{os_name}-single-bad.conf"
                original = "options 'root=UUID=abc rw console=ttyS0,9600n8'\n"
                entry.write_text(original)
                single_bad = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(
                        ARCH_LOADER_ENTRY=str(entry),
                        ARCH_SYSTEMD_VERSION="260",
                    ),
                )
                self.assertNotEqual(single_bad.returncode, 0)
                self.assertIn("serial console token is not", single_bad.stdout + single_bad.stderr)
                self.assertEqual(entry.read_text(), original)
            with self.subTest(os_name=os_name, case="single-added"):
                entry = self.root / f"{os_name}-single-added.conf"
                entry.write_text("options 'root=UUID=abc rw'\n")
                single_added = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(
                        ARCH_LOADER_ENTRY=str(entry),
                        ARCH_SYSTEMD_VERSION="260",
                    ),
                )
                self.assertEqual(single_added.returncode, 0, single_added.stdout + single_added.stderr)
                self.assertEqual(
                    entry.read_text(),
                    "options 'console=ttyS0,115200n8 root=UUID=abc rw'\n",
                )
            with self.subTest(os_name=os_name, case="bare-a0"):
                entry = self.root / f"{os_name}-bare-a0.conf"
                original = b"options example=x\xa0console=ttyS0,115200n8\n"
                entry.write_bytes(original)
                bare = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(bare.returncode, 0)
                self.assertIn("encoding changes", bare.stdout + bare.stderr)
                self.assertNotIn("execution completed", bare.stdout)
                self.assertEqual(entry.read_bytes(), original)
                self.assertEqual(list(entry.parent.glob(entry.name + ".*")), [])
            with self.subTest(os_name=os_name, case="nonbmp-dropped"):
                entry = self.root / f"{os_name}-nonbmp-dropped.conf"
                original = (
                    b"options console=ttyS0,115200n8 \xf0\x9f\x98\x80"
                    b"console=ttyS0,9600n8\n"
                )
                entry.write_bytes(original)
                dropped = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertNotEqual(dropped.returncode, 0)
                self.assertIn("encoding changes", dropped.stdout + dropped.stderr)
                self.assertNotIn("execution completed", dropped.stdout)
                self.assertEqual(entry.read_bytes(), original)
            with self.subTest(os_name=os_name, case="single-v259-added"):
                entry = self.root / f"{os_name}-single-v259-added.conf"
                entry.write_text("options 'root=UUID=abc rw'\n")
                v259 = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(
                        ARCH_LOADER_ENTRY=str(entry),
                        ARCH_SYSTEMD_VERSION="259",
                    ),
                )
                self.assertEqual(v259.returncode, 0, v259.stdout + v259.stderr)
                self.assertEqual(
                    entry.read_text(),
                    "options console=ttyS0,115200n8 'root=UUID=abc rw'\n",
                )
            with self.subTest(os_name=os_name, case="single-v259-inside"):
                entry = self.root / f"{os_name}-single-v259-inside.conf"
                original_text = "options 'root=UUID=abc rw console=ttyS0,115200n8'\n"
                entry.write_text(original_text)
                inside = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(
                        ARCH_LOADER_ENTRY=str(entry),
                        ARCH_SYSTEMD_VERSION="259",
                    ),
                )
                self.assertNotEqual(inside.returncode, 0)
                self.assertIn("serial console token is not", inside.stdout + inside.stderr)
                self.assertEqual(entry.read_text(), original_text)
            with self.subTest(os_name=os_name, case="single-probe-259"):
                self._executable(
                    "bootctl",
                    "#!/bin/sh\nprintf '%s\\n' 'systemd 259 (259.1-1-arch)'\n",
                )
                entry = self.root / f"{os_name}-single-probe-259.conf"
                entry.write_text("options 'root=UUID=abc rw'\n")
                probed = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(ARCH_LOADER_ENTRY=str(entry)),
                )
                self.assertEqual(probed.returncode, 0, probed.stdout + probed.stderr)
                self.assertEqual(
                    entry.read_text(),
                    "options console=ttyS0,115200n8 'root=UUID=abc rw'\n",
                )
            with self.subTest(os_name=os_name, case="verify-short-read"):
                entry = self.root / f"{os_name}-verify-short-read.conf"
                original = b"options root=UUID=abc rw\n"
                entry.write_bytes(original)
                count = self.root / f"{os_name}-cat-count"
                failed = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(
                        ARCH_LOADER_ENTRY=str(entry),
                        ARCH_CAT_FAIL_AFTER="1",
                        ARCH_CAT_COUNT_FILE=str(count),
                    ),
                )
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn("boot entry unreadable", failed.stdout + failed.stderr)
                self.assertNotIn("execution completed", failed.stdout)
                self.assertEqual(entry.read_bytes(), original)
                self.assertEqual(list(entry.parent.glob(entry.name + ".*")), [])
            with self.subTest(os_name=os_name, case="verify-open-quote"):
                entry = self.root / f"{os_name}-verify-open-quote.conf"
                original_text = "options '\n"
                entry.write_text(original_text)
                opened = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(
                        ARCH_LOADER_ENTRY=str(entry),
                        ARCH_SYSTEMD_VERSION="260",
                    ),
                )
                self.assertNotEqual(opened.returncode, 0)
                self.assertIn("serial console was not added", opened.stdout + opened.stderr)
                self.assertEqual(entry.read_text(), original_text)
                self.assertEqual(list(entry.parent.glob(entry.name + ".*")), [])
            with self.subTest(os_name=os_name, case="bsd-sed"):
                if not Path("/usr/bin/sed").is_file():
                    continue
                entry = self.root / f"{os_name}-bsd-sed.conf"
                entry.write_text("options rw\n")
                bsd = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(
                        ARCH_LOADER_ENTRY=str(entry),
                        ARCH_FIXTURE_SED="/usr/bin/sed",
                    ),
                )
                self.assertEqual(bsd.returncode, 0, bsd.stdout + bsd.stderr)
                self.assertEqual(entry.read_text().split()[1], token)
                quoted = self.root / f"{os_name}-bsd-quoted.conf"
                quoted.write_text('options "root=UUID=abc rw"\n')
                bsd_quoted = subprocess.run(
                    ["/bin/bash", str(script)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=self._env(
                        ARCH_LOADER_ENTRY=str(quoted),
                        ARCH_FIXTURE_SED="/usr/bin/sed",
                    ),
                )
                self.assertEqual(bsd_quoted.returncode, 0, bsd_quoted.stdout + bsd_quoted.stderr)
                self.assertEqual(
                    quoted.read_text(),
                    'options "console=ttyS0,115200n8 root=UUID=abc rw"\n',
                )

    def test_ssm_timeout_prints_the_serial_console(self) -> None:
        text = (REPOSITORY / "vm-images/scripts/packer-build-and-test.sh").read_text()
        self.assertIn("did not come Online in Session Manager", text)
        self.assertLess(
            text.index("get-console-output"),
            text.index("did not come Online in Session Manager") + 400,
        )

    def test_cloud_init_units_are_enabled_without_an_sshd_cycle(self) -> None:
        root = self.root / "image"
        unit_dir = root / "usr/lib/systemd/system"
        unit_dir.mkdir(parents=True)
        for name in (
            "cloud-init-local.service",
            "cloud-init-main.service",
            "cloud-config.service",
            "cloud-final.service",
        ):
            (unit_dir / name).write_text("[Unit]\n")
        result = self._guest(
            "\n".join(
                [
                    f'root_mnt="{root}"',
                    "enable_cloud_init",
                ]
            )
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        wants = root / "etc/systemd/system/multi-user.target.wants"
        for name in (
            "cloud-init-local.service",
            "cloud-init-main.service",
            "cloud-config.service",
            "cloud-final.service",
        ):
            self.assertTrue((wants / name).is_symlink(), name)
        self.assertFalse((wants / "cloud-init.service").exists())
        self.assertFalse(
            (root / "etc/systemd/system/sshd.service.d/10-after-cloud-init.conf").exists()
        )
        self.assertNotIn("After=cloud-final.service", GUEST.read_text())

    def test_cloud_init_accepts_the_older_unit_name(self) -> None:
        root = self.root / "image"
        unit_dir = root / "usr/lib/systemd/system"
        unit_dir.mkdir(parents=True)
        for name in ("cloud-init.service", "cloud-final.service"):
            (unit_dir / name).write_text("[Unit]\n")
        result = self._guest(
            "\n".join(
                [
                    f'root_mnt="{root}"',
                    "enable_cloud_init",
                ]
            )
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        wants = root / "etc/systemd/system/multi-user.target.wants"
        self.assertTrue((wants / "cloud-init.service").is_symlink())
        self.assertFalse((wants / "cloud-init-main.service").exists())

    def test_cloud_init_refuses_a_root_without_the_service(self) -> None:
        root = self.root / "image"
        unit_dir = root / "usr/lib/systemd/system"
        unit_dir.mkdir(parents=True)
        (unit_dir / "cloud-final.service").write_text("[Unit]\n")
        result = self._guest(
            "\n".join(
                [
                    f'root_mnt="{root}"',
                    "enable_cloud_init",
                ]
            )
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cloud-init service not installed", result.stderr)

    def test_x86_bootstrap_is_a_mount_before_its_children(self) -> None:
        mount_log = self.root / "mount.log"
        self._mount_fakes()
        bootstrap = self.root / "bootstrap"
        (bootstrap / "mnt").mkdir(parents=True)
        root = self.root / "root"
        result = self._guest(
            "\n".join(
                [
                    f'root_mnt="{root}"',
                    f'mount_x86_bootstrap "{bootstrap}"',
                    f'umount_x86_bootstrap "{bootstrap}"',
                ]
            ),
            MOUNT_LOG=str(mount_log),
            ESP_MODE="same",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lines = mount_log.read_text().splitlines()
        self_bind = f"--bind {bootstrap} {bootstrap}"
        root_bind = f"--bind {root} {bootstrap}/mnt"
        self.assertLess(lines.index(self_bind), lines.index(root_bind))
        self.assertLess(lines.index(root_bind), lines.index(f"--bind {root}/boot {bootstrap}/mnt/boot"))
        self.assertEqual(lines[-1], f"-R {bootstrap}")

    def test_x86_umount_drops_pacstrap_mounts_before_the_scratch_disk(self) -> None:
        mount_log = self.root / "mount.log"
        self._mount_fakes()
        bootstrap = self.root / "bootstrap"
        (bootstrap / "mnt").mkdir(parents=True)
        result = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root / "root"}"',
                    f'umount_x86_bootstrap "{bootstrap}"',
                ]
            ),
            MOUNT_LOG=str(mount_log),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lines = mount_log.read_text().splitlines()
        disk = f"{bootstrap}/mnt"
        self.assertLess(lines.index(f"-R {disk}"), lines.index(f"-R {bootstrap}"))
        self.assertIn(f"releasing holders of {disk}", (self.root / "guest.log").read_text())

    def test_x86_bootstrap_binds_the_esp(self) -> None:
        mount_log = self.root / "mount.log"
        self._mount_fakes()
        bootstrap = self.root / "bootstrap"
        (bootstrap / "mnt").mkdir(parents=True)
        root = self.root / "root"
        result = self._guest(
            "\n".join(
                [
                    f'root_mnt="{root}"',
                    f'mount_x86_esp "{bootstrap}"',
                    f'umount_x86_bootstrap "{bootstrap}"',
                ]
            ),
            MOUNT_LOG=str(mount_log),
            ESP_MODE="same",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lines = mount_log.read_text().splitlines()
        self.assertIn(f"--bind {root}/boot {bootstrap}/mnt/boot", lines)
        self.assertIn(f"-R {bootstrap}/mnt", lines)

    def test_x86_bootstrap_accepts_a_repeated_esp_source(self) -> None:
        self._mount_fakes()
        bootstrap = self.root / "bootstrap"
        (bootstrap / "mnt").mkdir(parents=True)
        result = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root / "root"}"',
                    f'mount_x86_esp "{bootstrap}"',
                ]
            ),
            MOUNT_LOG=str(self.root / "mount.log"),
            ESP_MODE="duplicate",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("findmnt -n -f -o SOURCE", GUEST.read_text())

    def test_x86_bootstrap_refuses_a_different_esp_mount(self) -> None:
        self._mount_fakes()
        bootstrap = self.root / "bootstrap"
        (bootstrap / "mnt").mkdir(parents=True)
        result = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root / "root"}"',
                    f'mount_x86_esp "{bootstrap}"',
                ]
            ),
            MOUNT_LOG=str(self.root / "mount.log"),
            ESP_MODE="different",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "ESP is not mounted in the bootstrap",
            (self.root / "guest.log").read_text(),
        )

    def test_ena_is_added_to_the_initramfs_only_when_the_module_file_exists(self) -> None:
        guest = GUEST.read_text()
        self.assertIn("ena.ko", guest)
        self.assertIn("extra/ena.ko", guest)
        self.assertIn("MODULES=(${ec2_modules})", guest)
        self.assertNotIn("MODULES=(nvme nvme-core ena)", guest)
        self.assertIn("ena is not built in and not a module", guest)
        self.assertNotIn("builds it in", guest)

    def test_arm_builds_the_pinned_ena_driver(self) -> None:
        guest = GUEST.read_text()
        arm = guest.split("install_arm() {", 1)[1].split("\nmount_target() {", 1)[0]
        self.assertLess(arm.index("install_arm_ena"), arm.index("select_arm_boot"))
        self.assertIn("ena_linux_3.0.0", guest)
        self.assertIn(
            "0003036caf093e3c871d0bb07a75c5d2611d5f3ead921efa1a68fedaf740c058",
            guest,
        )
        self.assertIn("BUILD_KERNEL=", guest)
        self.assertIn("KERNEL_BUILD_DIR=", guest)
        self.assertIn('"${root_mnt}/usr/lib/modules/"*/build', guest)
        self.assertNotIn('"-aarch64-ARCH"', guest)
        self.assertIn("linux-aarch64 linux-aarch64-headers gcc make", guest)
        self.assertIn("modules_install", guest)
        self.assertIn("timeout 1500", guest)
        self.assertIn("ena module was not installed", guest)
        self.assertIn("remove_arm_build_packages", guest)
        self.assertNotIn("build packages left installed", guest)
        ena = guest.split("install_arm_ena() {", 1)[1].split("\nremove_arm_build_packages() {", 1)[0]
        self.assertLess(ena.index("select_arm_kver"), ena.index("BUILD_KERNEL="))
        self.assertIn('modinfo -k "${ARM_KVER}" ena', ena)
        self.assertNotIn("local kver", ena)
        common = guest.split("configure_common() {", 1)[1].split("\numount_target() {", 1)[0]
        check = common.split("select_boot_kver", 1)[1].split('modinfo -k "${kver}" ena', 1)[0]
        self.assertNotIn("break", check)
        umount = guest.split("umount_target() {", 1)[1].split("\n# SSM", 1)[0]
        self.assertIn('umount_disk "${root_mnt}/boot"', umount)
        self.assertIn('umount_disk "${root_mnt}"', umount)
        self.assertNotIn('umount "${root_mnt}"\n', umount)

    def test_arm_build_packages_must_be_absent(self) -> None:
        self._executable(
            "chroot",
            "\n".join(
                [
                    "#!/bin/sh",
                    'printf "%s\\n" "$*" >> "$CHROOT_LOG"',
                    'case "$*" in',
                    '  *"pacman -Rns"*)',
                    '    [ "$FAIL_REMOVE" = 1 ] && exit 1',
                    "    exit 0",
                    "    ;;",
                    '  *"pacman -Q"*)',
                    '    [ "$STILL_INSTALLED" = 1 ] && exit 0',
                    '    if [ "$QUERY_FAIL" = 1 ]; then',
                    '      echo "error: failed to init transaction (unable to lock database)" >&2',
                    "      exit 1",
                    "    fi",
                    '    if [ "$QUERY_OTHER" = 1 ]; then',
                    '      echo "error: package database was not found" >&2',
                    "      exit 1",
                    "    fi",
                    '    if [ "$QUERY_SUFFIX" = 1 ]; then',
                    '      echo "error: package \'gcc\' was not found due to a database read failure" >&2',
                    "      exit 1",
                    "    fi",
                    '    if [ "$QUERY_BOTH" = 1 ]; then',
                    '      echo "error: corrupt database entry" >&2',
                    '      echo "error: package \'gcc\' was not found" >&2',
                    "      exit 1",
                    "    fi",
                    '    if [ "$QUERY_TRAIL" = 1 ]; then',
                    '      printf \'%s\\n%s\' "error: package \'gcc\' was not found" "error: database read failed" >&2',
                    "      exit 1",
                    "    fi",
                    "    pkg=$(printf '%s\\n' \"$*\" | awk '{print $NF}')",
                    '    echo "error: package \'${pkg}\' was not found" >&2',
                    "    exit 1",
                    "    ;;",
                    "esac",
                    "exit 0",
                    "",
                ]
            ),
        )
        kept = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "remove_arm_build_packages",
                ]
            ),
            CHROOT_LOG=str(self.root / "chroot.log"),
            FAIL_REMOVE="1",
        )
        self.assertNotEqual(kept.returncode, 0)
        self.assertIn(
            "build packages were not removed",
            (self.root / "guest.log").read_text(),
        )
        left = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "remove_arm_build_packages",
                ]
            ),
            CHROOT_LOG=str(self.root / "chroot.log"),
            STILL_INSTALLED="1",
        )
        self.assertNotEqual(left.returncode, 0)
        self.assertIn(
            "build package still installed: gcc",
            (self.root / "guest.log").read_text(),
        )
        gone = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "remove_arm_build_packages",
                ]
            ),
            CHROOT_LOG=str(self.root / "chroot.log"),
        )
        self.assertEqual(gone.returncode, 0, gone.stdout + gone.stderr)
        failed = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "remove_arm_build_packages",
                ]
            ),
            CHROOT_LOG=str(self.root / "chroot.log"),
            QUERY_FAIL="1",
        )
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn(
            "could not query build package: gcc",
            (self.root / "guest.log").read_text(),
        )
        other = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "remove_arm_build_packages",
                ]
            ),
            CHROOT_LOG=str(self.root / "chroot.log"),
            QUERY_OTHER="1",
        )
        self.assertNotEqual(other.returncode, 0)
        self.assertIn(
            "could not query build package: gcc",
            (self.root / "guest.log").read_text(),
        )
        suffix = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "remove_arm_build_packages",
                ]
            ),
            CHROOT_LOG=str(self.root / "chroot.log"),
            QUERY_SUFFIX="1",
        )
        self.assertNotEqual(suffix.returncode, 0)
        self.assertIn(
            "could not query build package: gcc",
            (self.root / "guest.log").read_text(),
        )
        both = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "remove_arm_build_packages",
                ]
            ),
            CHROOT_LOG=str(self.root / "chroot.log"),
            QUERY_BOTH="1",
        )
        self.assertNotEqual(both.returncode, 0)
        self.assertIn(
            "could not query build package: gcc",
            (self.root / "guest.log").read_text(),
        )
        trail = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "remove_arm_build_packages",
                ]
            ),
            CHROOT_LOG=str(self.root / "chroot.log"),
            QUERY_TRAIL="1",
        )
        self.assertNotEqual(trail.returncode, 0)
        self.assertIn(
            "could not query build package: gcc",
            (self.root / "guest.log").read_text(),
        )

    def test_arm_pacman_keeps_the_kernel_ena_was_built_for(self) -> None:
        script = (
            REPOSITORY
            / "vm-images/aws/archlinux/build/arch-arm64/scripts/system_arch_pacman.sh"
        )
        self._executable(
            "sudo",
            "\n".join(
                [
                    "#!/bin/sh",
                    'printf "%s\\n" "$*" >> "$SUDO_LOG"',
                    'case "$1" in',
                    "  pacman)",
                    "    shift",
                    '    case "$1" in',
                    "      -Qlq)",
                    '        case "$FAKE_QLQ" in',
                    "          ko)",
                    '            printf "%s\\n" "/usr/lib/modules/${FAKE_KVER}/kernel/drivers/net/ethernet/amazon/ena/ena.ko"',
                    "            ;;",
                    "          none)",
                    '            printf "%s\\n" "/boot/Image"',
                    "            ;;",
                    "          two)",
                    '            printf "%s\\n" "/usr/lib/modules/${FAKE_KVER}/pkgbase"',
                    '            printf "%s\\n" "/usr/lib/modules/7.9.0-1-aarch64-ARCH/pkgbase"',
                    "            ;;",
                    "          *)",
                    '            printf "%s\\n" "/usr/lib/modules/${FAKE_KVER}/modules.dep"',
                    "            ;;",
                    "        esac",
                    "        ;;",
                    "    esac",
                    "    ;;",
                    "  modinfo)",
                    '    [ "$FAKE_MODINFO" = fail ] && exit 1',
                    "    ;;",
                    "  test)",
                    "    exit 0",
                    "    ;;",
                    "  cat)",
                    "    printf '%s\\n' 'options console=ttyS0,115200n8 root=UUID rw'",
                    "    ;;",
                    "  grep)",
                    '    case "$2" in',
                    "      -c)",
                    "        printf '%s\\n' 1",
                    "        ;;",
                    "      *)",
                    "        printf '%s\\n' 'options console=ttyS0,115200n8 root=UUID rw'",
                    "        ;;",
                    "    esac",
                    "    ;;",
                    "  sed|systemctl|pacman-key)",
                    "    exit 0",
                    "    ;;",
                    "esac",
                    "exit 0",
                    "",
                ]
            ),
        )
        self._executable("uname", "#!/bin/sh\nprintf '%s\\n' arm64\n")
        sudo_log = self.root / "sudo.log"
        kept = subprocess.run(
            ["/bin/bash", str(script)],
            capture_output=True,
            text=True,
            check=False,
            env=self._env(
                SUDO_LOG=str(sudo_log),
                FAKE_KVER="7.4.0-4-aarch64-ARCH",
            ),
        )
        self.assertEqual(kept.returncode, 0, kept.stdout + kept.stderr)
        logged = sudo_log.read_text()
        self.assertIn("pacman -Syu --noconfirm --ignore linux-aarch64", logged)
        self.assertIn("modinfo -k 7.4.0-4-aarch64-ARCH ena", logged)
        missing = subprocess.run(
            ["/bin/bash", str(script)],
            capture_output=True,
            text=True,
            check=False,
            env=self._env(
                SUDO_LOG=str(sudo_log),
                FAKE_KVER="7.4.0-4-aarch64-ARCH",
                FAKE_MODINFO="fail",
            ),
        )
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn(
            "ena missing for boot kernel 7.4.0-4-aarch64-ARCH",
            missing.stderr,
        )
        owned = subprocess.run(
            ["/bin/bash", str(script)],
            capture_output=True,
            text=True,
            check=False,
            env=self._env(
                SUDO_LOG=str(sudo_log),
                FAKE_KVER="7.4.0-4-aarch64-ARCH",
                FAKE_QLQ="ko",
            ),
        )
        self.assertEqual(owned.returncode, 0, owned.stdout + owned.stderr)
        self.assertIn("modinfo -k 7.4.0-4-aarch64-ARCH ena", sudo_log.read_text())
        absent = subprocess.run(
            ["/bin/bash", str(script)],
            capture_output=True,
            text=True,
            check=False,
            env=self._env(
                SUDO_LOG=str(sudo_log),
                FAKE_KVER="7.4.0-4-aarch64-ARCH",
                FAKE_QLQ="none",
            ),
        )
        self.assertNotEqual(absent.returncode, 0)
        self.assertIn("linux-aarch64 module tree missing", absent.stderr)
        doubled = subprocess.run(
            ["/bin/bash", str(script)],
            capture_output=True,
            text=True,
            check=False,
            env=self._env(
                SUDO_LOG=str(sudo_log),
                FAKE_KVER="7.4.0-4-aarch64-ARCH",
                FAKE_QLQ="two",
            ),
        )
        self.assertNotEqual(doubled.returncode, 0)
        self.assertIn("more than one linux-aarch64 module tree", doubled.stderr)
        x86 = (
            REPOSITORY
            / "vm-images/aws/archlinux/build/arch/scripts/system_arch_pacman.sh"
        ).read_text()
        self.assertNotIn("--ignore", x86)

    def test_arm_kver_is_the_headers_tree_not_the_older_modules_dir(self) -> None:
        modules = self.root / "usr" / "lib" / "modules"
        (modules / "7.1.6-1-aarch64-ARCH").mkdir(parents=True)
        (modules / "7.4.0-4-aarch64-ARCH" / "build").mkdir(parents=True)
        selected = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "select_arm_kver",
                    "select_boot_kver",
                    'printf "%s %s\\n" "$ARM_KVER" "$kver"',
                ]
            )
        )
        self.assertEqual(selected.returncode, 0, selected.stdout + selected.stderr)
        self.assertEqual(
            selected.stdout.strip(),
            "7.4.0-4-aarch64-ARCH 7.4.0-4-aarch64-ARCH",
        )
        (modules / "7.9.0-1-aarch64-ARCH" / "build").mkdir(parents=True)
        doubled = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "select_arm_kver",
                ]
            )
        )
        self.assertNotEqual(doubled.returncode, 0)
        self.assertIn(
            "more than one linux-aarch64 build tree",
            (self.root / "guest.log").read_text(),
        )

    def test_x86_boot_kver_refuses_a_second_module_tree(self) -> None:
        modules = self.root / "usr" / "lib" / "modules"
        (modules / "6.12.1-arch1-1").mkdir(parents=True)
        one = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "select_boot_kver",
                    'printf "%s\\n" "$kver"',
                ]
            )
        )
        self.assertEqual(one.returncode, 0, one.stdout + one.stderr)
        self.assertEqual(one.stdout.strip(), "6.12.1-arch1-1")
        (modules / "6.6.1-arch1-1").mkdir()
        two = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "select_boot_kver",
                ]
            )
        )
        self.assertNotEqual(two.returncode, 0)
        self.assertIn(
            "more than one kernel module tree",
            (self.root / "guest.log").read_text(),
        )

    def test_arm_replaces_the_tarball_resolv_symlink(self) -> None:
        arm = GUEST.read_text().split("install_arm()", 1)[1].split("\nmount_target()", 1)[0]
        remove = 'rm -f "${root_mnt}/etc/resolv.conf"'
        copy = 'cp /etc/resolv.conf "${root_mnt}/etc/resolv.conf"'
        self.assertLess(arm.index(remove), arm.index(copy))

    def test_arm_boot_uses_image_and_the_generated_initramfs(self) -> None:
        boot = self.root / "boot"
        boot.mkdir()
        (boot / "Image").write_text("kernel")
        (boot / "Image.gz").write_text("compressed")
        ready = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "select_arm_boot",
                    'printf "%s %s %s\\n" "$linux_path" "$initrd_path" "$efi_name"',
                ]
            )
        )
        self.assertEqual(ready.returncode, 0, ready.stdout + ready.stderr)
        self.assertEqual(ready.stdout.strip(), "/Image /initramfs-linux.img BOOTAA64.EFI")
        missing = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "select_arm_boot",
                    "require_generated_boot_files",
                ]
            )
        )
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("boot files missing after mkinitcpio", (self.root / "guest.log").read_text())
        (boot / "initramfs-linux.img").write_text("initramfs")
        present = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "select_arm_boot",
                    "require_generated_boot_files",
                    'printf "%s %s\\n" "$linux_path" "$initrd_path"',
                ]
            )
        )
        self.assertEqual(present.returncode, 0, present.stdout + present.stderr)
        self.assertEqual(present.stdout.strip(), "/Image /initramfs-linux.img")

    def test_arm_boot_rejects_a_compressed_kernel_name(self) -> None:
        boot = self.root / "boot"
        boot.mkdir()
        (boot / "Image.gz").write_text("compressed")
        result = self._guest(
            "\n".join(
                [
                    f'root_mnt="{self.root}"',
                    "select_arm_boot",
                ]
            )
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            f"kernel missing on the ESP: {self.root}/boot/Image",
            (self.root / "guest.log").read_text(),
        )
