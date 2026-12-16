"""Runtime checks for vpnctl.

Stubs stand in for ip, sudo, ssh, and ssh-keyscan so the suite does not
open a tunnel or touch the operator home. bash and python3 come from PATH.
"""

from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock


REPOSITORY = Path(__file__).resolve().parents[1]
WRAPPER = REPOSITORY / "vm-images/common/scripts/vpnctl"
INNER = REPOSITORY / "vm-images/common/scripts/vpnctl-inner.sh"


def _write_exec(path: Path, content: str) -> None:
    path.write_text(content)
    path.chmod(0o700)


class VpnctlRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        # Drop symlink ancestors such as /var -> /private/var. The auth
        # cleanup refuses every symlink component, including those.
        self.root = Path(self.temporary.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.runtime = self.root / "runtime"
        self.runtime.mkdir()
        self.runtime.chmod(0o700)
        self.work = self.root / "work"
        self.work.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.sudo_log = self.root / "sudo.log"
        self.keyscan_log = self.root / "keyscan.log"
        self.keygen_log = self.root / "keygen.log"
        self.ssh_log = self.root / "ssh.log"
        bash = shutil.which("bash")
        python = shutil.which("python3")
        self.assertIsNotNone(bash, "bash is required")
        self.assertIsNotNone(python, "python3 is required")
        self.bash = bash
        self.python = python
        (self.bin / "bash").symlink_to(bash)
        (self.bin / "python3").symlink_to(python)
        _write_exec(
            self.bin / "ip",
            "#!/bin/sh\n"
            "addr=\"${IP_STUB_ADDR:-}\"\n"
            "[ -n \"$addr\" ] || exit 0\n"
            "echo \"2: tun0 inet ${addr}\"\n",
        )
        _write_exec(
            self.bin / "sudo",
            "#!/bin/sh\n"
            "printf '%s\\n' \"$*\" >> \"${SUDO_LOG:?}\"\n"
            "if [ \"$1\" = -n ]; then\n"
            "  shift\n"
            "fi\n"
            "exec /usr/bin/sudo -n \"$@\"\n",
        )
        _write_exec(
            self.bin / "seq",
            "#!/bin/sh\n"
            "i=$1\n"
            "last=$2\n"
            "while [ \"$i\" -le \"$last\" ]; do\n"
            "  echo \"$i\"\n"
            "  i=$((i + 1))\n"
            "done\n",
        )
        _write_exec(
            self.bin / "ssh-keyscan",
            "#!/bin/sh\n"
            "echo called >> \"${KEYSCAN_LOG:?}\"\n"
            "[ \"${KEYSCAN_RC:-0}\" = 0 ] || exit \"${KEYSCAN_RC}\"\n"
            "printf '%s\\n' \"${KEYSCAN_LINE:-}\"\n"
            "exit 0\n",
        )
        _write_exec(
            self.bin / "ssh-keygen",
            "#!/bin/sh\n"
            "printf '%s\\n' \"$*\" >> \"${KEYGEN_LOG:?}\"\n"
            "if [ \"$1\" = -F ]; then\n"
            "  exec /usr/bin/ssh-keygen \"$@\"\n"
            "fi\n"
            "exit 99\n",
        )
        _write_exec(
            self.bin / "ssh",
            "#!/bin/sh\n"
            "printf '%s\\n' \"$*\" >> \"${SSH_LOG:?}\"\n"
            "printf '%s' \"${SSH_STUB_MSG:-}\"\n"
            "exit \"${SSH_STUB_RC:-255}\"\n",
        )
        _write_exec(self.bin / "nc", "#!/bin/sh\nexit \"${NC_STUB_RC:-0}\"\n")
        _write_exec(self.bin / "curl", "#!/bin/sh\nprintf '%s' \"${CURL_STUB_CODE:-200}\"\n")

    @staticmethod
    def stop(proc: subprocess.Popen[bytes]) -> None:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    def env(self, **extra: str) -> dict[str, str]:
        base = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "TMPDIR": str(self.root / "tmp"),
            "XDG_RUNTIME_DIR": str(self.runtime),
            "SUDO_LOG": str(self.sudo_log),
            "KEYSCAN_LOG": str(self.keyscan_log),
            "KEYGEN_LOG": str(self.keygen_log),
            "SSH_LOG": str(self.ssh_log),
            "GITLAB_HOST": "",
        }
        (self.root / "tmp").mkdir(exist_ok=True)
        base.update(extra)
        return base

    def run_wrapper(self, *args: str, cwd: Path | None = None, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [self.bash, str(WRAPPER), *args],
            cwd=cwd or self.work,
            env=self.env(**extra),
            capture_output=True,
            text=True,
            check=False,
        )

    def run_inner(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [self.bash, str(INNER), *args],
            cwd=self.work,
            env=self.env(**extra),
            capture_output=True,
            text=True,
            check=False,
        )

    def run_trust(self, **extra: str) -> subprocess.CompletedProcess[str]:
        script = f'source "{INNER}"\ninit_state\ninstall_gitlab_host_trust\n'
        return subprocess.run(
            [self.bash, "-c", script],
            cwd=self.work,
            env=self.env(**extra),
            capture_output=True,
            text=True,
            check=False,
        )

    def test_scripts_do_not_source_a_checkout_or_call_ssh_keygen(self) -> None:
        wrapper = WRAPPER.read_text()
        inner = INNER.read_text()
        self.assertNotIn("$PWD/.env", wrapper)
        self.assertNotIn(".claude/.env", wrapper)
        self.assertIn("ENV_FILE", wrapper)
        self.assertIn("absolute path", wrapper)
        self.assertIn("os.O_NOFOLLOW", wrapper)
        self.assertIn("os.O_NONBLOCK", wrapper)
        self.assertIn("os.fstat", wrapper)
        self.assertNotIn("handle.read()", wrapper)
        off_branch = wrapper.split("off)", 1)[1].split(";;", 1)[0]
        self.assertIn("unset VPN_PASSWORD", off_branch)
        self.assertLess(off_branch.index("unset VPN_PASSWORD"), off_branch.index('"$INNER"'))
        self.assertNotIn("ssh-keygen -t", inner)
        self.assertNotIn("ssh-keygen -q", inner)
        self.assertIn("ssh-keygen -F", inner)
        self.assertIn("UpdateHostKeys=no", inner)
        self.assertIn("sudo -n python3", inner)
        self.assertNotIn("tr -d '[:space:]'", inner)
        self.assertIn("os.fsencode", inner)
        self.assertIn("os.fsencode(auth)", inner)
        self.assertNotIn("part.decode", inner)
        self.assertIn("os.O_CREAT | os.O_APPEND", inner)
        self.assertIn('payload = b"\\n" + line + b"\\n"', inner)
        self.assertNotIn("needs_nl", inner)
        self.assertIn("quote_openvpn_arg", inner)
        self.assertIn('b"--auth-user-pass"', inner)
        self.assertIn('b" \\t\\n\\v\\f\\r"', inner)
        self.assertIn('b"\\xef\\xbb\\xbf"', inner)
        self.assertIn('b"</" + name + b">"', inner)
        self.assertNotIn("Auth file not needed", inner)
        self.assertEqual(inner.count('rm -f "$VPN_AUTH_FILE"'), 1)
        self.assertEqual(inner.count("remove_vpn_secrets || return 1"), 4)
        self.assertIn("place_auth_for_drop_user", inner)
        self.assertIn("abandon_auth_dir", inner)
        self.assertIn('token == b"user"', inner)
        self.assertIn('token == b"group"', inner)
        self.assertNotIn("getgrouplist", inner)
        self.assertNotIn("getgrgid", inner)
        on_body = inner.split("vpn_on()", 1)[1]
        self.assertLess(
            on_body.index("validate_profile_group"),
            on_body.index("printf '%s\\n%s\\n' \"$VPN_USERNAME\" \"$VPN_PASSWORD\""),
        )
        self.assertIn("auth.location", inner)
        self.assertIn("VPNCTL_AUTH_ROOT", inner)
        self.assertNotIn("tr -d '\\r'", inner)
        self.assertNotIn('data.replace(b"\\r", b"")', inner)
        self.assertNotIn('chmod 600 "$kh" || die', inner)
        self.assertIn('chmod 600 "$kh" || return 1', inner)
        self.assertNotIn("os.O_TRUNC", inner)
        self.assertNotIn('open(path, "r+b")', inner)
        self.assertNotIn('open(path, "wb")', inner)
        self.assertNotIn(': >"$kh"', inner)
        self.assertIn("os.fstat", inner)
        self.assertIn("os.fchown", inner)
        self.assertNotIn("os.lstat", inner)
        self.assertNotIn("sudo -n install", inner)
        self.assertEqual(inner.count("walk-auth-root"), 1)
        self.assertIn("os.O_NOFOLLOW", inner)
        self.assertIn("pidfd_open", inner)
        self.assertEqual(inner.count("os.pidfd_open"), 1)
        self.assertEqual(inner.count('signal_our_openvpn "$pid"'), 1)
        self.assertLess(inner.index("os.pidfd_open"), inner.index("signal.SIGTERM"))
        self.assertLess(inner.index("signal.SIGTERM"), inner.index("signal.SIGKILL"))
        self.assertLess(inner.index("signal.SIGKILL"), inner.index("os.close(pidfd)"))
        self.assertIn("walk-auth-root", inner)
        self.assertIn("pidfd_send_signal", inner)
        self.assertNotIn("sudo kill", inner)
        self.assertNotIn("sudo -n rm -f", inner)
        self.assertNotIn('encoding="utf-8", newline="\\n"', inner)
        self.assertNotIn("/tmp", inner)
        for source in (wrapper, inner):
            self.assertNotIn("op" + "://", source)
            self.assertNotIn("\u2014", source)
            self.assertNotIn("\u2013", source)

    def test_checkout_dotenv_is_not_executed(self) -> None:
        marker = self.work / "pwned"
        (self.work / ".env").write_text(
            f'touch "{marker}"\n'
            "VPN_USERNAME=user\n"
            "VPN_PASSWORD=secret\n"
            "VPN_OVPN=client\n"
        )
        (self.work / ".env").chmod(0o600)

        started = self.run_wrapper("on")
        checked = self.run_wrapper("verify")

        self.assertNotEqual(started.returncode, 0, started.stderr)
        self.assertIn("missing VPN secrets", started.stderr)
        self.assertFalse(marker.exists(), started.stderr + checked.stderr)
        self.assertNotIn("VERIFY OK", checked.stdout)

    def test_explicit_env_file_still_loads(self) -> None:
        marker = self.work / "pwned"
        (self.work / ".env").write_text(f'touch "{marker}"\n')
        creds = self.root / "credentials.env"
        creds.write_text(
            'VPN_USERNAME=user\n'
            'VPN_PASSWORD=secret\n'
            'VPN_OVPN="client\ndev tun\nremote vpn.example 1194"\n'
        )
        creds.chmod(0o600)

        result = self.run_wrapper("on", ENV_FILE=str(creds))

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("openvpn not installed", result.stderr)
        self.assertNotIn("missing VPN secrets", result.stderr)
        self.assertFalse(marker.exists())

    def test_basename_env_file_is_not_sourced_from_path(self) -> None:
        marker = self.root / "sourced-from-path"
        _write_exec(
            self.bin / "credentials.env",
            "#!/bin/sh\n"
            f"touch {marker}\n"
            "VPN_USERNAME=user\n"
            "VPN_PASSWORD=secret\n"
            "VPN_OVPN=client\n",
        )
        local = self.work / "credentials.env"
        local.write_text(
            "VPN_USERNAME=user\n"
            "VPN_PASSWORD=secret\n"
            "VPN_OVPN=client\n"
        )
        local.chmod(0o600)

        result = self.run_wrapper("on", ENV_FILE="credentials.env")

        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertIn("absolute", result.stderr)
        self.assertFalse(marker.exists(), result.stderr)
        self.assertNotIn("openvpn not installed", result.stderr)

    def test_shared_tmp_is_not_the_state_dir(self) -> None:
        shared = self.root / "shared-runtime"
        shared.mkdir()
        shared.chmod(0o777)
        scratch = self.root / "scratch"
        scratch.mkdir()

        result = self.run_inner(
            "status",
            XDG_RUNTIME_DIR=str(shared),
            TMPDIR=str(scratch),
        )

        state = self.home / ".local/state/vpnctl"
        self.assertTrue(state.is_dir(), result.stderr)
        self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o700)
        self.assertFalse((shared / "vpnctl").exists(), result.stderr)
        self.assertFalse((scratch / "vpnctl").exists(), result.stderr)
        self.assertNotEqual(result.returncode, 0)

    def test_private_runtime_dir_is_used(self) -> None:
        result = self.run_inner("status")

        state = self.runtime / "vpnctl"
        self.assertTrue(state.is_dir(), result.stderr)
        self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o700)
        self.assertFalse((self.home / ".local/state/vpnctl").exists())

    def test_symlink_state_dir_is_refused(self) -> None:
        target = self.root / "target"
        target.mkdir()
        link = self.root / "link"
        link.symlink_to(target, target_is_directory=True)

        result = self.run_inner("status", VPNCTL_STATE_DIR=str(link))

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("symlink", result.stderr)
        self.assertFalse((target / "openvpn.pid").exists())

    def test_other_owner_state_dir_is_refused(self) -> None:
        _write_exec(self.bin / "id", "#!/bin/sh\nif [ \"$1\" = -u ]; then echo 65534; exit 0; fi\nexit 0\n")

        result = self.run_inner("status")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("owner uid mismatch", result.stderr)

    def test_existing_shared_state_dir_is_refused(self) -> None:
        state = self.root / "shared-state"
        state.mkdir()
        state.chmod(0o777)
        sleeper = subprocess.Popen(["/bin/sleep", "30"])
        self.addCleanup(self.stop, sleeper)
        planted = state / "openvpn.pid"
        planted.write_text(str(sleeper.pid))
        extra = state / "planted"
        extra.write_text("planted\n")
        extra.chmod(0o666)

        result = self.run_inner("off", VPNCTL_STATE_DIR=str(state))

        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertIn("mode", result.stderr)
        self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o777)
        self.assertEqual(planted.read_text(), str(sleeper.pid))
        self.assertTrue(extra.exists())
        self.assertFalse(self.sudo_log.exists())
        self.assertIsNone(sleeper.poll())

    def test_off_does_not_signal_a_foreign_pid(self) -> None:
        state = self.root / "state"
        state.mkdir()
        state.chmod(0o700)
        sleeper = subprocess.Popen(["/bin/sleep", "30"])
        self.addCleanup(self.stop, sleeper)
        (state / "openvpn.pid").write_text(str(sleeper.pid))
        (state / "auth.txt").write_text("user\nsecret\n")
        (state / "client.ovpn").write_text("dev tun\n")

        result = self.run_inner("off", VPNCTL_STATE_DIR=str(state))

        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("not signaling", result.stderr)
        self.assert_no_kill()
        self.assertIsNone(sleeper.poll())
        self.assertFalse((state / "openvpn.pid").exists())
        self.assertFalse((state / "auth.txt").exists())
        self.assertFalse((state / "client.ovpn").exists())

    def test_off_does_not_signal_a_lookalike_process(self) -> None:
        state = self.root / "state"
        state.mkdir()
        state.chmod(0o700)
        config = state / "client.ovpn"
        pid_file = state / "openvpn.pid"
        log_file = state / "openvpn.log"
        decoy = self.bin / "openvpn"
        decoy.symlink_to(self.python)
        proc = subprocess.Popen(
            [
                str(decoy),
                "-c",
                "import time; time.sleep(30)",
                "--config",
                str(config),
                "--daemon",
                "vpnctl",
                "--writepid",
                str(pid_file),
                "--log",
                str(log_file),
            ]
        )
        self.addCleanup(self.stop, proc)
        pid_file.write_text(str(proc.pid))

        result = self.run_inner("off", VPNCTL_STATE_DIR=str(state))

        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("not signaling", result.stderr)
        self.assert_no_kill()
        self.assertIsNone(proc.poll())

    def assert_no_kill(self) -> None:
        if not self.sudo_log.exists():
            return
        self.assertNotIn("kill", self.sudo_log.read_text().split())

    def _spawn_named(self, binary: Path, args: list[str], *, as_root: bool = False) -> subprocess.Popen[str]:
        command = [str(binary), *args]
        if as_root:
            command = ["/usr/bin/sudo", "-n", *command]
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.stop, proc)
        return proc

    def _wait_file(self, path: Path) -> str:
        for _ in range(50):
            if path.exists() and path.read_text().strip():
                return path.read_text().strip()
            time.sleep(0.05)
        self.fail(f"timed out waiting for {path.name}")

    def test_off_rejects_inexact_comm_and_empty_argv_fields(self) -> None:
        if not Path("/proc/self/exe").exists():
            return
        state = self.root / "state"
        state.mkdir()
        state.chmod(0o700)
        binary = self.root / "openvpn"
        shutil.copy(os.path.realpath(self.python), binary)
        binary.chmod(0o755)
        config = state / "client.ovpn"
        pid_file = state / "openvpn.pid"
        ready = state / "ready"
        spaced = (
            "import ctypes, time\n"
            "ctypes.CDLL('libc.so.6').prctl(15, b'open vpn')\n"
            f"open({str(ready)!r}, 'w').write('ready')\n"
            "time.sleep(60)\n"
        )
        spaced_proc = self._spawn_named(
            binary,
            ["-c", spaced, "--config", str(config), "--daemon", "vpnctl", "--writepid", str(pid_file)],
        )
        self._wait_file(ready)
        pid_file.write_text(str(spaced_proc.pid))
        spaced_result = self.run_inner("off", VPNCTL_STATE_DIR=str(state))
        self.assertNotEqual(spaced_result.returncode, 0, spaced_result.stdout + spaced_result.stderr)
        self.assertIn("not signaling", spaced_result.stderr)
        self.assert_no_kill()
        self.assertIsNone(spaced_proc.poll())

        self.sudo_log.unlink(missing_ok=True)
        ready.unlink()
        gapped = self._spawn_named(
            binary,
            [
                "-c",
                f"open({str(ready)!r}, 'w').write('ready')\nimport time; time.sleep(60)\n",
                "--config",
                "",
                str(config),
                "--daemon",
                "vpnctl",
                "--writepid",
                str(pid_file),
            ],
        )
        self._wait_file(ready)
        pid_file.write_text(str(gapped.pid))
        gapped_result = self.run_inner("off", VPNCTL_STATE_DIR=str(state))
        self.assertNotEqual(gapped_result.returncode, 0, gapped_result.stdout + gapped_result.stderr)
        self.assertIn("not signaling", gapped_result.stderr)
        self.assert_no_kill()
        self.assertIsNone(gapped.poll())

    def test_off_signals_a_root_openvpn_inspected_with_sudo(self) -> None:
        self.assertIn("sudo -n python3", INNER.read_text())
        if not Path("/proc/self/exe").exists():
            return
        if subprocess.run(["/usr/bin/sudo", "-n", "true"], capture_output=True).returncode != 0:
            return
        state = self.root / "state"
        state.mkdir()
        state.chmod(0o700)
        binary = self.root / "openvpn"
        shutil.copy(os.path.realpath(self.python), binary)
        binary.chmod(0o755)
        config = state / "client.ovpn"
        pid_file = state / "openvpn.pid"
        ready = state / "child.pid"
        ready.write_text("")
        ready.chmod(0o666)
        code = (
            "import os, time\n"
            f"open({str(ready)!r}, 'w').write(str(os.getpid()))\n"
            "time.sleep(60)\n"
        )
        parent = self._spawn_named(
            binary,
            ["-c", code, "--config", str(config), "--daemon", "vpnctl", "--writepid", str(pid_file)],
            as_root=True,
        )
        child = self._wait_file(ready)
        self.addCleanup(subprocess.run, ["/usr/bin/sudo", "-n", "kill", "-KILL", child], check=False)
        hidden = subprocess.run(["/usr/bin/readlink", f"/proc/{child}/exe"], capture_output=True)
        self.assertNotEqual(hidden.returncode, 0, hidden.stdout)
        pid_file.write_text(child)

        result = self.run_inner("off", VPNCTL_STATE_DIR=str(state))

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("VPN disconnected", result.stdout)
        self.assertIn("pidfd_send_signal", self.sudo_log.read_text())
        self.assert_no_kill()
        try:
            parent.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.fail(result.stdout + result.stderr)
        self.assertNotEqual(subprocess.run(["/bin/ps", "-p", child], capture_output=True).returncode, 0)

    def _public_line(self, host: str = "gitlab.example") -> tuple[str, str]:
        key = self.root / "id_ed25519"
        key.unlink(missing_ok=True)
        key.with_suffix(".pub").unlink(missing_ok=True)
        subprocess.run(
            ["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "fixture", "-f", str(key)],
            check=True,
            capture_output=True,
            text=True,
        )
        _kind, blob, *_rest = (key.with_suffix(".pub")).read_text().split()
        digest = hashlib.sha256(base64.b64decode(blob)).digest()
        fingerprint = "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")
        return f"{host} {_kind} {blob}", fingerprint

    def test_existing_known_hosts_entry_is_preserved(self) -> None:
        line, _fingerprint = self._public_line()
        ssh_dir = self.home / ".ssh"
        ssh_dir.mkdir(mode=0o700)
        known = ssh_dir / "known_hosts"
        known.write_text(line + "\n")
        before = known.read_bytes()

        result = self.run_trust(
            GITLAB_HOST="gitlab.example",
            KEYSCAN_LINE="gitlab.example ssh-ed25519 AAAA-from-scan",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(known.read_bytes(), before)
        self.assertFalse(self.keyscan_log.exists(), result.stderr)
        self.assertFalse(self.keygen_log.exists(), result.stderr)

    def test_hashed_known_hosts_entry_is_existing_trust(self) -> None:
        line, _fingerprint = self._public_line()
        ssh_dir = self.home / ".ssh"
        ssh_dir.mkdir(mode=0o700)
        known = ssh_dir / "known_hosts"
        known.write_text(line + "\n")
        subprocess.run(
            ["/usr/bin/ssh-keygen", "-H", "-f", str(known)],
            check=True,
            capture_output=True,
            text=True,
        )
        before = known.read_bytes()
        self.assertIn(b"|1|", before)

        result = self.run_trust(GITLAB_HOST="gitlab.example")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(known.read_bytes(), before)
        self.assertFalse(self.keyscan_log.exists(), result.stderr)
        logged = self.keygen_log.read_text()
        self.assertIn("-F", logged)
        self.assertNotIn("-H", logged)

    def test_supplied_known_host_is_appended_without_a_scan(self) -> None:
        line, _fingerprint = self._public_line()
        supplied = self.home / ".config/vpnctl/gitlab-known-host"
        supplied.parent.mkdir(parents=True)
        supplied.write_text("# comment\n\n" + line + "\n")
        supplied.chmod(0o600)

        result = self.run_trust(GITLAB_HOST="gitlab.example", KEYSCAN_LINE="should-not-run")

        known = self.home / ".ssh/known_hosts"
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(known.read_text(), "\n" + line + "\n")
        self.assertEqual(stat.S_IMODE(known.stat().st_mode), 0o600)
        self.assertFalse(self.keyscan_log.exists(), result.stderr)
        self.assertFalse(self.keygen_log.exists())

    def test_bad_supplied_host_or_mode_does_not_write_known_hosts(self) -> None:
        line, _fingerprint = self._public_line("other.example")
        supplied = self.root / "gitlab-known-host"
        supplied.write_text(line + "\n")
        supplied.chmod(0o600)

        wrong_host = self.run_trust(
            GITLAB_HOST="gitlab.example",
            GITLAB_KNOWN_HOST_FILE=str(supplied),
        )
        supplied.chmod(0o644)
        wrong_mode = self.run_trust(
            GITLAB_HOST="gitlab.example",
            GITLAB_KNOWN_HOST_FILE=str(supplied),
        )

        self.assertNotEqual(wrong_host.returncode, 0, wrong_host.stderr)
        self.assertNotEqual(wrong_mode.returncode, 0, wrong_mode.stderr)
        self.assertIn("mode", wrong_mode.stderr)
        self.assertFalse((self.home / ".ssh/known_hosts").exists())
        self.assertFalse(self.keyscan_log.exists())

    def test_scan_failure_or_mismatch_leaves_known_hosts_unchanged(self) -> None:
        line, fingerprint = self._public_line()
        failed = self.run_trust(
            GITLAB_HOST="gitlab.example",
            GITLAB_HOST_FINGERPRINT=fingerprint,
            KEYSCAN_RC="1",
        )
        mismatched = self.run_trust(
            GITLAB_HOST="gitlab.example",
            GITLAB_HOST_FINGERPRINT="SHA256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            KEYSCAN_LINE=line,
        )

        self.assertNotEqual(failed.returncode, 0, failed.stderr)
        self.assertIn("unchanged", failed.stderr)
        self.assertNotEqual(mismatched.returncode, 0, mismatched.stderr)
        self.assertIn("unchanged", mismatched.stderr)
        self.assertFalse((self.home / ".ssh/known_hosts").exists())
        self.assertFalse(self.keygen_log.exists())

    def test_matching_fingerprint_appends_only_that_key(self) -> None:
        line, fingerprint = self._public_line()
        scanned = "gitlab.example,10.9.9.9 " + " ".join(line.split()[1:])

        result = self.run_trust(
            GITLAB_HOST="gitlab.example",
            GITLAB_HOST_FINGERPRINT=fingerprint,
            KEYSCAN_LINE=scanned,
        )

        known = self.home / ".ssh/known_hosts"
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(known.read_text(), "\n" + line + "\n")
        self.assertNotIn("10.9.9.9", known.read_text())
        self.assertFalse(self.keygen_log.exists())

    def test_profile_missing_final_newline_is_not_glued(self) -> None:
        raw = "client\ndev tun\nremote vpn.example 1194"
        encoded = base64.b64encode(raw.encode("utf-8")).decode("ascii")
        cases = (
            ("raw", {"VPN_OVPN": raw}),
            ("base64", {"VPN_CONFIG_BASE64": encoded}),
        )
        script = f'source "{INNER}"\ninit_state\nmaterialize_ovpn_config\nattach_auth_user_pass\n'
        for label, extra in cases:
            with self.subTest(label=label):
                state = self.root / f"ovpn-{label}"
                state.mkdir()
                state.chmod(0o700)
                result = subprocess.run(
                    [self.bash, "-c", script],
                    cwd=self.work,
                    env=self.env(VPNCTL_STATE_DIR=str(state), **extra),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                config = state / "client.ovpn"
                self.assertEqual(result.returncode, 0, result.stderr)
                text = config.read_text()
                self.assertNotIn("1194auth-user-pass", text)
                self.assertIn("remote vpn.example 1194\n", text)
                self.assertTrue(text.endswith("\n"), text)
                self.assertIn("auth-user-pass ", text)
                self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o600)

        preserved = (
            ("cr", b"dev tun\n--auth-user-pass\r/original/auth.txt\n"),
            ("inline", b"dev tun\n<auth-user-pass>\nauth-user-pass\nsecret\n</auth-user-pass>\n"),
            ("inline-cr", b"dev tun\n--<auth-user-pass>\r\nuser\nsecret\n</auth-user-pass>\r\n"),
        )
        for label, body in preserved:
            encoded = base64.b64encode(body).decode("ascii")
            cases = (
                ("raw-" + label, {"VPN_OVPN": body.decode("ascii")}, body),
                ("base64-" + label, {"VPN_CONFIG_BASE64": encoded}, body),
            )
            for name, extra, expect in cases:
                with self.subTest(label=name):
                    state = self.root / f"ovpn-{name}"
                    state.mkdir()
                    state.chmod(0o700)
                    result = subprocess.run(
                        [self.bash, "-c", script],
                        cwd=self.work,
                        env=self.env(VPNCTL_STATE_DIR=str(state), **extra),
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    config = state / "client.ovpn"
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(config.read_bytes(), expect)
                    self.assertNotIn(str(state / "auth.txt").encode(), config.read_bytes())

    def test_already_connected_installs_supplied_trust(self) -> None:
        line, fingerprint = self._public_line()
        supplied = self.root / "gitlab-known-host"
        supplied.write_text(line + "\n")
        supplied.chmod(0o600)
        up = {
            "GITLAB_HOST": "gitlab.example",
            "VPNCTL_IFACE": "tun0",
            "IP_STUB_ADDR": "10.8.0.2/32",
            "VPN_USERNAME": "user",
            "VPN_PASSWORD": "secret",
            "VPN_OVPN": "client\n",
        }

        from_file = self.run_inner("on", GITLAB_KNOWN_HOST_FILE=str(supplied), **up)

        known = self.home / ".ssh/known_hosts"
        self.assertEqual(from_file.returncode, 0, from_file.stdout + from_file.stderr)
        self.assertIn("Already connected", from_file.stdout)
        self.assertEqual(known.read_text(), "\n" + line + "\n")
        self.assertFalse(self.keyscan_log.exists(), from_file.stderr)
        self.assertNotIn("openvpn not installed", from_file.stderr)
        known.unlink()

        scanned = "gitlab.example,10.9.9.9 " + " ".join(line.split()[1:])
        from_pin = self.run_inner(
            "on",
            GITLAB_HOST_FINGERPRINT=fingerprint,
            KEYSCAN_LINE=scanned,
            **up,
        )
        self.assertEqual(from_pin.returncode, 0, from_pin.stdout + from_pin.stderr)
        self.assertIn("Already connected", from_pin.stdout)
        self.assertEqual(known.read_text(), "\n" + line + "\n")
        self.assertNotIn("10.9.9.9", known.read_text())
        self.assertTrue(self.keyscan_log.exists(), from_pin.stderr)

    def test_already_connected_missing_trust_leaves_the_tunnel_up(self) -> None:
        state = self.root / "up-state"
        state.mkdir()
        state.chmod(0o700)
        planted = state / "client.ovpn"
        planted.write_text("client\n")
        auth = state / "auth.txt"
        auth.write_text("user\nsecret\n")

        result = self.run_inner(
            "on",
            VPNCTL_STATE_DIR=str(state),
            GITLAB_HOST="gitlab.example",
            VPNCTL_IFACE="tun0",
            IP_STUB_ADDR="10.8.0.2/32",
            VPN_USERNAME="user",
            VPN_PASSWORD="secret",
            VPN_OVPN="client\n",
        )

        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Already connected", result.stdout)
        self.assertIn("no SSH trust", result.stderr)
        self.assertIn("left unchanged", result.stderr)
        self.assertEqual(planted.read_text(), "client\n")
        self.assertEqual(auth.read_text(), "user\nsecret\n")
        self.assertFalse((self.home / ".ssh/known_hosts").exists())
        self.assertFalse(self.sudo_log.exists())
        self.assertFalse(self.keyscan_log.exists())

    def test_up_tunnel_keeps_auth_file_for_renegotiation(self) -> None:
        state = self.root / "fresh-state"
        up = self.root / "tunnel-up"
        _write_exec(
            self.bin / "ip",
            "#!/bin/sh\n"
            "if [ -f \"${IP_UP_FILE:-}\" ]; then\n"
            "  echo \"2: tun0 inet 10.8.0.2/32\"\n"
            "fi\n"
            "exit 0\n",
        )
        _write_exec(self.bin / "openvpn", "#!/bin/sh\nexit 99\n")
        _write_exec(
            self.bin / "sudo",
            "#!/bin/sh\n"
            "printf '%s\\n' \"$*\" >> \"${SUDO_LOG:?}\"\n"
            "if [ \"$1\" = -n ]; then\n"
            "  shift\n"
            "fi\n"
            "case \"$1\" in\n"
            "  true|chown)\n"
            "    exit 0\n"
            "    ;;\n"
            "  openvpn)\n"
            "    pidf=\"\"\n"
            "    logf=\"\"\n"
            "    prev=\"\"\n"
            "    for arg in \"$@\"; do\n"
            "      if [ \"$prev\" = --writepid ]; then\n"
            "        pidf=$arg\n"
            "      elif [ \"$prev\" = --log ]; then\n"
            "        logf=$arg\n"
            "      fi\n"
            "      prev=$arg\n"
            "    done\n"
            "    if [ -n \"$pidf\" ]; then\n"
            "      printf '%s\\n' \"$$\" > \"$pidf\"\n"
            "    fi\n"
            "    if [ -n \"$logf\" ]; then\n"
            "      printf '%s\\n' started > \"$logf\"\n"
            "    fi\n"
            "    : > \"${IP_UP_FILE:?}\"\n"
            "    exit 0\n"
            "    ;;\n"
            "esac\n"
            "exit 99\n",
        )

        result = self.run_inner(
            "on",
            VPNCTL_STATE_DIR=str(state),
            IP_UP_FILE=str(up),
            VPN_USERNAME="user",
            VPN_PASSWORD="secret",
            VPN_OVPN="dev tun\nremote vpn.example 1194\n",
        )

        auth = state / "auth.txt"
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("VPN connected", result.stdout)
        self.assertEqual(auth.read_text(), "user\nsecret\n")
        self.assertEqual(stat.S_IMODE(auth.stat().st_mode), 0o600)

    def test_drop_user_auth_file_is_outside_the_state_dir(self) -> None:
        drop_uid = subprocess.check_output(["/usr/bin/id", "-u", "nobody"], text=True).strip()
        me = subprocess.check_output(["/usr/bin/id", "-un"], text=True).strip()
        self.assertRegex(drop_uid, r"^[0-9]+$")
        self.assertNotEqual(drop_uid, str(os.getuid()))
        # Placement refuses an ancestor the profile user cannot search.
        # The per-user temp directory is mode 0700, so auth roots for this
        # test live under a world-searchable temporary directory.
        auth_tmp = None
        for candidate in (Path("/tmp"), Path("/var/tmp")):
            resolved = candidate.resolve()
            path = resolved
            searchable = resolved.is_dir()
            while searchable:
                info = path.lstat()
                if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                    searchable = False
                    break
                if stat.S_IMODE(info.st_mode) & 0o001 == 0:
                    searchable = False
                    break
                if path.parent == path:
                    break
                path = path.parent
            if searchable:
                auth_tmp = resolved
                break
        self.assertIsNotNone(auth_tmp)
        self.auth_base = auth_tmp / ("vpnctl-" + os.urandom(8).hex())
        self.auth_base.mkdir(mode=0o711)
        self.auth_base.chmod(0o711)
        self.addCleanup(shutil.rmtree, self.auth_base, ignore_errors=True)
        up = self.root / "tunnel-up"
        _write_exec(
            self.bin / "ip",
            "#!/bin/sh\n"
            "if [ -f \"${IP_UP_FILE:-}\" ]; then\n"
            "  echo \"2: tun0 inet 10.8.0.2/32\"\n"
            "fi\n"
            "exit 0\n",
        )
        _write_exec(self.bin / "openvpn", "#!/bin/sh\nexit 99\n")
        _write_exec(
            self.bin / "sudo",
            "#!/bin/sh\n"
            "printf '%s\\n' \"$*\" >> \"${SUDO_LOG:?}\"\n"
            "if [ \"$1\" = -n ]; then\n"
            "  shift\n"
            "fi\n"
            "grant() {\n"
            "  saved=\"\"\n"
            "  if [ -d \"$1\" ] && [ ! -w \"$1\" ]; then\n"
            "    saved=$(/usr/bin/stat -f '%OLp' \"$1\")\n"
            "    chmod u+w \"$1\"\n"
            "  fi\n"
            "  printf '%s' \"$saved\"\n"
            "}\n"
            "restore() {\n"
            "  if [ -n \"$2\" ]; then\n"
            "    chmod \"$2\" \"$1\"\n"
            "  fi\n"
            "}\n"
            "case \"$1\" in\n"
            "  true|chown)\n"
            "    exit 0\n"
            "    ;;\n"
            "  openvpn)\n"
            "    if [ -n \"${OPENVPN_RC:-}\" ]; then\n"
            "      exit \"$OPENVPN_RC\"\n"
            "    fi\n"
            "    pidf=\"\"\n"
            "    logf=\"\"\n"
            "    prev=\"\"\n"
            "    for arg in \"$@\"; do\n"
            "      if [ \"$prev\" = --writepid ]; then\n"
            "        pidf=$arg\n"
            "      elif [ \"$prev\" = --log ]; then\n"
            "        logf=$arg\n"
            "      fi\n"
            "      prev=$arg\n"
            "    done\n"
            "    if [ -n \"$pidf\" ]; then\n"
            "      printf '%s\\n' \"$$\" > \"$pidf\"\n"
            "    fi\n"
            "    if [ -n \"$logf\" ]; then\n"
            "      printf '%s\\n' started > \"$logf\"\n"
            "    fi\n"
            "    : > \"${IP_UP_FILE:?}\"\n"
            "    exit 0\n"
            "    ;;\n"
            "  install)\n"
            "    shift\n"
            "    is_dir=0\n"
            "    mode=\"\"\n"
            "    while [ $# -gt 0 ]; do\n"
            "      case \"$1\" in\n"
            "        -d) is_dir=1; shift ;;\n"
            "        -o|-g) shift 2 ;;\n"
            "        -m) mode=$2; shift 2 ;;\n"
            "        --) shift; break ;;\n"
            "        *) break ;;\n"
            "      esac\n"
            "    done\n"
            "    if [ \"$is_dir\" = 1 ]; then\n"
            "      parent=$(dirname \"$1\")\n"
            "      saved=$(grant \"$parent\")\n"
            "      mkdir -p -- \"$1\" || exit 1\n"
            "      chmod \"$mode\" \"$1\" || exit 1\n"
            "      restore \"$parent\" \"$saved\"\n"
            "      exit 0\n"
            "    fi\n"
            "    cp -- \"$1\" \"$2\" || exit 1\n"
            "    chmod \"$mode\" \"$2\" || exit 1\n"
            "    dir=$(dirname \"$2\")\n"
            "    chmod a-x \"$dir\" || exit 1\n"
            "    exit 0\n"
            "    ;;\n"
            "  rm)\n"
            "    shift\n"
            "    [ \"$1\" = -f ] && shift\n"
            "    [ \"$1\" = -- ] && shift\n"
            "    rm -f -- \"$1\"\n"
            "    exit 0\n"
            "    ;;\n"
            "  rmdir)\n"
            "    shift\n"
            "    [ \"$1\" = -- ] && shift\n"
            "    parent=$(dirname \"$1\")\n"
            "    saved=$(grant \"$parent\")\n"
            "    rmdir -- \"$1\" 2>/dev/null || true\n"
            "    restore \"$parent\" \"$saved\"\n"
            "    exit 0\n"
            "    ;;\n"
            "  python3)\n"
            "    script=$3\n"
            "    case \"$script\" in\n"
            "      *pidfd_open*)\n"
            "        exit 1\n"
            "        ;;\n"
            "      *os.lstat*)\n"
            "        path=$4\n"
            "        uid=$5\n"
            "        dir=$(dirname \"$path\")\n"
            "        chmod 700 \"$dir\" || exit 1\n"
            "        if [ -L \"$path\" ] || [ ! -f \"$path\" ]; then\n"
            "          exit 1\n"
            "        fi\n"
            "        mode=$(/usr/bin/stat -c '%a' \"$path\" 2>/dev/null || /usr/bin/stat -f '%OLp' \"$path\")\n"
            "        if [ \"$mode\" != 400 ]; then\n"
            "          exit 1\n"
            "        fi\n"
            "        if [ \"$uid\" != \"${AUTH_STAT_UID:?}\" ]; then\n"
            "          exit 1\n"
            "        fi\n"
            "        exit 0\n"
            "        ;;\n"
            "      *os.unlink*)\n"
            "        if [ \"${AUTH_DELETE_FAIL:-}\" = 1 ]; then\n"
            "          exit 1\n"
            "        fi\n"
            "        parent=$4\n"
            "        token=$5\n"
            "        rest=${parent#/}\n"
            "        acc=\"\"\n"
            "        while [ -n \"$rest\" ]; do\n"
            "          part=${rest%%/*}\n"
            "          acc=\"$acc/$part\"\n"
            "          if [ -L \"$acc\" ]; then\n"
            "            exit 1\n"
            "          fi\n"
            "          if [ \"$rest\" = \"$part\" ]; then\n"
            "            break\n"
            "          fi\n"
            "          rest=${rest#*/}\n"
            "        done\n"
            "        dir=\"$parent/$token\"\n"
            "        if [ -L \"$dir\" ]; then\n"
            "          exit 1\n"
            "        fi\n"
            "        if [ -d \"$dir\" ]; then\n"
            "          chmod u+rwx \"$dir\" || exit 1\n"
            "          rm -f -- \"$dir/auth.txt\"\n"
            "          rmdir -- \"$dir\" 2>/dev/null || true\n"
            "        fi\n"
            "        exit 0\n"
            "        ;;\n"
            "      *walk-auth-root*)\n"
            "        parent=$4\n"
            "        token=$5\n"
            "        src=$6\n"
            "        uid=$7\n"
            "        if [ \"$uid\" != \"${AUTH_STAT_UID:?}\" ]; then\n"
            "          echo \"ERROR: auth file owner is not the profile user\" >&2\n"
            "          exit 1\n"
            "        fi\n"
            "        rest=${parent#/}\n"
            "        acc=\"\"\n"
            "        while [ -n \"$rest\" ]; do\n"
            "          part=${rest%%/*}\n"
            "          acc=\"$acc/$part\"\n"
            "          if [ -L \"$acc\" ]; then\n"
            "            echo \"ERROR: refusing auth root symlink\" >&2\n"
            "            exit 1\n"
            "          fi\n"
            "          if [ -d \"$acc\" ]; then\n"
            "            mode=$(/usr/bin/stat -c '%a' \"$acc\" 2>/dev/null || /usr/bin/stat -f '%OLp' \"$acc\")\n"
            "            last=${mode#${mode%?}}\n"
            "            case \"$last\" in\n"
            "              1|3|5|7) ;;\n"
            "              *) echo \"ERROR: auth root is not traversable by the profile user\" >&2; exit 1 ;;\n"
            "            esac\n"
            "          elif [ -e \"$acc\" ]; then\n"
            "            echo \"ERROR: auth root is not traversable by the profile user\" >&2\n"
            "            exit 1\n"
            "          else\n"
            "            mkdir -m 711 -- \"$acc\" || exit 1\n"
            "            chmod 711 \"$acc\" || exit 1\n"
            "          fi\n"
            "          if [ \"$rest\" = \"$part\" ]; then\n"
            "            break\n"
            "          fi\n"
            "          rest=${rest#*/}\n"
            "        done\n"
            "        dir=\"$parent/$token\"\n"
            "        if [ -e \"$dir\" ] || [ -L \"$dir\" ]; then\n"
            "          exit 1\n"
            "        fi\n"
            "        mkdir -m 700 -- \"$dir\" || exit 1\n"
            "        chmod 700 \"$dir\" || exit 1\n"
            "        cp -- \"$src\" \"$dir/auth.txt\" || exit 1\n"
            "        chmod 400 \"$dir/auth.txt\" || exit 1\n"
            "        exit 0\n"
            "        ;;\n"
            "    esac\n"
            "    exit 1\n"
            "    ;;\n"
            "esac\n"
            "exit 99\n",
        )
        _write_exec(
            self.bin / "stat",
            "#!/bin/sh\n"
            "fmt=\"\"\n"
            "target=\"\"\n"
            "if [ \"$1\" = -c ] || [ \"$1\" = -f ]; then\n"
            "  fmt=$2\n"
            "  target=$3\n"
            "fi\n"
            "if [ -n \"${AUTH_ROOT:-}\" ] && [ \"$fmt\" = %u ]; then\n"
            "  case \"$target\" in\n"
            "    \"$AUTH_ROOT\"/*)\n"
            "      printf '%s\\n' \"${AUTH_STAT_UID}\"\n"
            "      exit 0\n"
            "      ;;\n"
            "  esac\n"
            "fi\n"
            "exec /usr/bin/stat \"$@\"\n",
        )

        def connect(label: str, profile: str, **extra: str) -> subprocess.CompletedProcess[str]:
            if up.exists():
                up.unlink()
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            state = self.root / f"drop-{label}"
            auth_root = self.auth_base / f"root-{label}"
            if extra.get("MAKE_ROOT", "1") == "1":
                auth_root.mkdir()
                auth_root.chmod(int(extra.get("ROOT_MODE", "0o711"), 8))
            env = {
                "VPNCTL_STATE_DIR": str(state),
                "IP_UP_FILE": str(up),
                "VPN_USERNAME": "user",
                "VPN_PASSWORD": "secret",
                "VPN_OVPN": profile,
                "VPNCTL_AUTH_ROOT": extra.get("VPNCTL_AUTH_ROOT", str(auth_root)),
                "AUTH_ROOT": extra.get("AUTH_ROOT", str(auth_root)),
                "AUTH_STAT_UID": extra.get("AUTH_STAT_UID", drop_uid),
            }
            if "OPENVPN_RC" in extra:
                env["OPENVPN_RC"] = extra["OPENVPN_RC"]
            if "AUTH_DELETE_FAIL" in extra:
                env["AUTH_DELETE_FAIL"] = extra["AUTH_DELETE_FAIL"]
            return self.run_inner("on", **env)

        def relocated(label: str, root: Path | None = None) -> tuple[Path, Path, Path]:
            state = self.root / f"drop-{label}"
            auth_root = root or (self.auth_base / f"root-{label}")
            token = (state / "auth.location").read_text()
            path = auth_root / token / "auth.txt"
            return state, auth_root, path

        def assert_no_entries(root: Path) -> None:
            mode = stat.S_IMODE(root.stat().st_mode)
            root.chmod(mode | 0o400)
            try:
                self.assertEqual(list(root.iterdir()), [])
            finally:
                root.chmod(mode)

        remote = "dev tun\nremote vpn.example 1194\n"
        with self.subTest(label="nobody"):
            result = connect("nobody", "user nobody\n" + remote)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            state, auth_root, path = relocated("nobody")
            config = (state / "client.ovpn").read_text()
            self.assertIn("VPN connected", result.stdout)
            self.assertRegex((state / "auth.location").read_text(), r"^[0-9a-f]{32}$")
            self.assertEqual(stat.S_IMODE((state / "auth.location").stat().st_mode), 0o600)
            self.assertFalse((state / "auth.txt").exists())
            self.assertTrue(path.is_file(), result.stderr)
            self.assertEqual(path.read_text(), "user\nsecret\n")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o400)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(auth_root.stat().st_mode), 0o711)
            self.assertIn(str(path), config)
            self.assertNotIn(str(state / "auth.txt"), config)
            log = self.sudo_log.read_text()
            self.assertIn("walk-auth-root", log)
            self.assertIn("os.fchown", log)
            self.assertNotIn("install -d", log)
            self.assertNotIn("-m 711", log)
            self.assert_no_kill()
            up.unlink()
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            stopped = self.run_inner(
                "off",
                VPNCTL_STATE_DIR=str(state),
                IP_UP_FILE=str(up),
                VPNCTL_AUTH_ROOT=str(auth_root),
                AUTH_ROOT=str(auth_root),
                AUTH_STAT_UID=drop_uid,
            )
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertIn("VPN disconnected", stopped.stdout)
            self.assertFalse(path.exists())
            self.assertFalse(path.parent.exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertIn("O_NOFOLLOW", self.sudo_log.read_text())
            self.assertNotIn(f"rm -f -- {path}", self.sudo_log.read_text())
            self.assertEqual(stat.S_IMODE(auth_root.stat().st_mode), 0o711)
            self.assert_no_kill()

        with self.subTest(label="proxy-password"):
            profile = "<http-proxy-user-pass>\nuser nobody\n</http-proxy-user-pass>\n" + remote
            result = connect("proxy", profile)
            state = self.root / "drop-proxy"
            auth_root = self.auth_base / "root-proxy"
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((state / "auth.txt").is_file())
            self.assertEqual(stat.S_IMODE((state / "auth.txt").stat().st_mode), 0o600)
            self.assertFalse((state / "auth.location").exists())
            assert_no_entries(auth_root)

        with self.subTest(label="proxy-then-user"):
            profile = (
                "<http-proxy-user-pass>\nuser nobody\n</http-proxy-user-pass>\n"
                "user nobody\n" + remote
            )
            result = connect("after", profile)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            _state, _root, path = relocated("after")
            self.assertTrue(path.is_file(), result.stderr)

        with self.subTest(label="same-user"):
            result = connect("self", f"user {me}\n" + remote)
            state = self.root / "drop-self"
            auth_root = self.auth_base / "root-self"
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((state / "auth.txt").is_file())
            self.assertFalse((state / "auth.location").exists())
            assert_no_entries(auth_root)

        with self.subTest(label="last-wins"):
            result = connect("last", f"user {me}\nuser nobody\n" + remote)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            _state, _root, path = relocated("last")
            self.assertTrue(path.is_file(), result.stderr)

        with self.subTest(label="last-wins-self"):
            result = connect("last-self", f"user nobody\nuser {me}\n" + remote)
            state = self.root / "drop-last-self"
            auth_root = self.auth_base / "root-last-self"
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((state / "auth.txt").is_file())
            assert_no_entries(auth_root)

        with self.subTest(label="dashed"):
            result = connect("dashed", "--user nobody\n" + remote)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            _state, _root, path = relocated("dashed")
            self.assertTrue(path.is_file(), result.stderr)

        with self.subTest(label="carriage-return"):
            result = connect("cr", "user\rnobody\n" + remote)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            _state, _root, path = relocated("cr")
            self.assertTrue(path.is_file(), result.stderr)

        with self.subTest(label="form-feed"):
            result = connect("ff", "user\fnobody\n" + remote)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            _state, _root, path = relocated("ff")
            self.assertTrue(path.is_file(), result.stderr)

        with self.subTest(label="bom"):
            result = connect("bom", "\ufeffuser nobody\n" + remote)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            _state, _root, path = relocated("bom")
            self.assertTrue(path.is_file(), result.stderr)

        with self.subTest(label="group-only"):
            import grp
            group_name = grp.getgrgid(os.getgid()).gr_name
            plain = (group_name[:1].isalpha() or group_name[:1] == "_") and all(
                ch.isalnum() or ch in "._-" for ch in group_name
            )
            if not plain:
                group_name = grp.getgrgid(0).gr_name
            result = connect("group", f"group {group_name}\n" + remote)
            state = self.root / "drop-group"
            auth_root = self.auth_base / "root-group"
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((state / "auth.txt").is_file())
            assert_no_entries(auth_root)

        with self.subTest(label="with-group"):
            import grp
            group_name = grp.getgrgid(os.getgid()).gr_name
            plain = (group_name[:1].isalpha() or group_name[:1] == "_") and all(
                ch.isalnum() or ch in "._-" for ch in group_name
            )
            if not plain:
                group_name = grp.getgrgid(0).gr_name
            result = connect("with-group", f"user nobody\ngroup {group_name}\n" + remote)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            _state, _root, path = relocated("with-group")
            self.assertTrue(path.is_file(), result.stderr)

        with self.subTest(label="missing-group"):
            result = connect(
                "missing-group",
                "user nobody\ngroup vpnctl_missing_group\n" + remote,
            )
            state = self.root / "drop-missing-group"
            auth_root = self.auth_base / "root-missing-group"
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("not a local group", result.stderr)
            self.assertFalse((state / "auth.txt").exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertEqual(list(auth_root.iterdir()), [])

        with self.subTest(label="group-inside-block"):
            profile = (
                "<http-proxy-user-pass>\ngroup vpnctl_missing_group\n"
                "</http-proxy-user-pass>\n"
                "user nobody\n" + remote
            )
            result = connect("group-block", profile)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            _state, _root, path = relocated("group-block")
            self.assertTrue(path.is_file(), result.stderr)

        with self.subTest(label="group-only-missing"):
            result = connect(
                "group-missing",
                "group vpnctl_missing_group\n" + remote,
            )
            state = self.root / "drop-group-missing"
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("not a local group", result.stderr)
            self.assertFalse((state / "auth.txt").exists())
            self.assertFalse((state / "auth.location").exists())

        with self.subTest(label="same-uid-missing-group"):
            result = connect(
                "self-missing-group",
                f"user {me}\ngroup vpnctl_missing_group\n" + remote,
            )
            state = self.root / "drop-self-missing-group"
            auth_root = self.auth_base / "root-self-missing-group"
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("not a local group", result.stderr)
            self.assertFalse((state / "auth.txt").exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertEqual(list(auth_root.iterdir()), [])

        with self.subTest(label="numeric-group"):
            import grp
            gid_text = str(os.getgid())
            try:
                grp.getgrnam(gid_text)
                gid_text = ""
            except KeyError:
                pass
            if not gid_text:
                for cand in ("4294967294", "999999"):
                    try:
                        grp.getgrnam(cand)
                    except KeyError:
                        gid_text = cand
                        break
            self.assertTrue(gid_text)
            result = connect(
                "numeric-group",
                f"user nobody\ngroup {gid_text}\n" + remote,
            )
            state = self.root / "drop-numeric-group"
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("not a local group", result.stderr)
            self.assertFalse((state / "auth.txt").exists())
            self.assertFalse((state / "auth.location").exists())

        with self.subTest(label="extra-argument"):
            result = connect("extra", "user nobody extra\n" + remote)
            state = self.root / "drop-extra"
            auth_root = self.auth_base / "root-extra"
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((state / "auth.txt").is_file())
            assert_no_entries(auth_root)

        with self.subTest(label="missing-root"):
            missing = self.auth_base / "missing-root"
            result = connect(
                "missing",
                "user nobody\n" + remote,
                MAKE_ROOT="0",
                VPNCTL_AUTH_ROOT=str(missing),
                AUTH_ROOT=str(missing),
            )
            state = self.root / "drop-missing"
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            _state, _root, path = relocated("missing", missing)
            self.assertTrue(path.is_file(), result.stderr)
            self.assertEqual(stat.S_IMODE(missing.stat().st_mode), 0o711)
            self.assertIn("walk-auth-root", self.sudo_log.read_text())
            self.assertNotIn("install -d", self.sudo_log.read_text())
            self.assertFalse((state / "auth.txt").exists())

        with self.subTest(label="shared-root"):
            result = connect("shared", "user nobody\n" + remote, ROOT_MODE="0o777")
            state = self.root / "drop-shared"
            auth_root = self.auth_base / "root-shared"
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("not a private traversable directory", result.stderr)
            self.assertFalse((state / "auth.txt").exists())
            self.assertFalse((state / "client.ovpn").exists())
            self.assertEqual(stat.S_IMODE(auth_root.stat().st_mode), 0o777)
            self.assertEqual(list(auth_root.iterdir()), [])

        with self.subTest(label="symlink-root"):
            real = self.auth_base / "real-auth"
            real.mkdir()
            link = self.auth_base / "link-auth"
            link.symlink_to(real, target_is_directory=True)
            result = connect(
                "link",
                "user nobody\n" + remote,
                MAKE_ROOT="0",
                VPNCTL_AUTH_ROOT=str(link),
            )
            state = self.root / "drop-link"
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("symlink", result.stderr)
            self.assertEqual(list(real.iterdir()), [])
            self.assertFalse((state / "auth.txt").exists())

        with self.subTest(label="relative-root"):
            result = connect(
                "relative",
                "user nobody\n" + remote,
                MAKE_ROOT="0",
                VPNCTL_AUTH_ROOT="relative/auth",
            )
            state = self.root / "drop-relative"
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("absolute", result.stderr)
            self.assertFalse((state / "auth.txt").exists())

        with self.subTest(label="dotdot-root"):
            dotted = str(self.root / "auth" / ".." / "escaped")
            result = connect(
                "dotdot",
                "user nobody\n" + remote,
                MAKE_ROOT="0",
                VPNCTL_AUTH_ROOT=dotted,
            )
            state = self.root / "drop-dotdot"
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("absolute", result.stderr)
            self.assertFalse((self.root / "escaped").exists())
            self.assertFalse((state / "auth.txt").exists())

        with self.subTest(label="bad-name"):
            result = connect("bad", "user ../nobody\n" + remote)
            state = self.root / "drop-bad"
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("not a local account name", result.stderr)
            self.assertFalse((state / "auth.txt").exists())

        with self.subTest(label="missing-account"):
            result = connect("missing-user", "user vpnctl_missing_user\n" + remote)
            state = self.root / "drop-missing-user"
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("not a local account", result.stderr)
            self.assertFalse((state / "auth.txt").exists())

        with self.subTest(label="wrong-owner"):
            result = connect("owner", "user nobody\n" + remote, AUTH_STAT_UID="1")
            state = self.root / "drop-owner"
            auth_root = self.auth_base / "root-owner"
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("owner is not the profile user", result.stderr)
            self.assertFalse((state / "auth.txt").exists())
            self.assertFalse((state / "auth.location").exists())
            assert_no_entries(auth_root)

        with self.subTest(label="foreign-pid-relocated"):
            state = self.root / "drop-foreign"
            auth_root = self.root / "root-foreign"
            state.mkdir()
            state.chmod(0o700)
            auth_root.mkdir()
            auth_root.chmod(0o711)
            token = "a" * 32
            planted = auth_root / token
            planted.mkdir()
            planted.chmod(0o700)
            secret = planted / "auth.txt"
            secret.write_text("user\nsecret\n")
            secret.chmod(0o400)
            (state / "auth.location").write_text(token)
            (state / "auth.txt").write_text("user\nsecret\n")
            (state / "client.ovpn").write_text("dev tun\n")
            sleeper = subprocess.Popen(["/bin/sleep", "30"])
            self.addCleanup(self.stop, sleeper)
            (state / "openvpn.pid").write_text(str(sleeper.pid))
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            stopped = self.run_inner(
                "off",
                VPNCTL_STATE_DIR=str(state),
                IP_UP_FILE=str(up),
                VPNCTL_AUTH_ROOT=str(auth_root),
                AUTH_ROOT=str(auth_root),
                AUTH_STAT_UID=drop_uid,
            )
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertIn("not signaling", stopped.stderr)
            self.assertIsNone(sleeper.poll())
            self.assert_no_kill()
            self.assertFalse(secret.exists())
            self.assertFalse(planted.exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertFalse((state / "auth.txt").exists())
            self.assertFalse((state / "client.ovpn").exists())
            self.assertFalse((state / "openvpn.pid").exists())

        with self.subTest(label="malformed-location"):
            state = self.root / "drop-malformed"
            auth_root = self.root / "root-malformed"
            state.mkdir()
            state.chmod(0o700)
            auth_root.mkdir()
            auth_root.chmod(0o711)
            token = "b" * 32
            planted = auth_root / token
            planted.mkdir()
            secret = planted / "auth.txt"
            secret.write_text("user\nsecret\n")
            (state / "auth.location").write_text(token + "\n")
            if up.exists():
                up.unlink()
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            stopped = self.run_inner(
                "off",
                VPNCTL_STATE_DIR=str(state),
                VPNCTL_AUTH_ROOT=str(auth_root),
                AUTH_ROOT=str(auth_root),
                AUTH_STAT_UID=drop_uid,
            )
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertIn("unexpected auth location", stopped.stderr)
            self.assertTrue(secret.is_file())
            self.assertEqual((state / "auth.location").read_text(), token + "\n")
            self.assertFalse(self.sudo_log.exists())

        with self.subTest(label="location-symlink"):
            state = self.root / "drop-loc-link"
            state.mkdir()
            state.chmod(0o700)
            target = state / "not-a-token"
            target.write_text("keep\n")
            (state / "auth.location").symlink_to(target)
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            stopped = self.run_inner(
                "off",
                VPNCTL_STATE_DIR=str(state),
                VPNCTL_AUTH_ROOT=str(self.root / "unused-auth"),
            )
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertIn("symlink", stopped.stderr)
            self.assertEqual(target.read_text(), "keep\n")
            self.assertTrue((state / "auth.location").is_symlink())

        with self.subTest(label="openvpn-fails"):
            result = connect("ovpn-fail", "user nobody\n" + remote, OPENVPN_RC="1")
            state = self.root / "drop-ovpn-fail"
            auth_root = self.auth_base / "root-ovpn-fail"
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("did not start", result.stderr)
            self.assertFalse((state / "auth.txt").exists())
            self.assertFalse((state / "auth.location").exists())
            assert_no_entries(auth_root)

        with self.subTest(label="openvpn-fails-lf-root"):
            trimmed = self.auth_base / "root-ovpn-fail-lf"
            selected = str(trimmed) + "\n"
            result = connect(
                "ovpn-fail-lf",
                "user nobody\n" + remote,
                OPENVPN_RC="1",
                VPNCTL_AUTH_ROOT=selected,
                AUTH_ROOT=selected,
            )
            state = self.root / "drop-ovpn-fail-lf"
            lf_root = Path(selected)
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse((state / "auth.txt").exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertFalse((state / "auth.root").exists())
            self.assertFalse((state / "client.ovpn").exists())
            self.assertTrue(lf_root.is_dir())
            assert_no_entries(lf_root)
            assert_no_entries(trimmed)

        with self.subTest(label="ancestor-symlink"):
            real = self.root / "real-ancestor"
            real.mkdir()
            link = self.root / "link-ancestor"
            link.symlink_to(real, target_is_directory=True)
            auth_real = real / "authroot"
            auth_real.mkdir()
            auth_real.chmod(0o711)
            state = self.root / "drop-ancestor"
            state.mkdir()
            state.chmod(0o700)
            token = "c" * 32
            planted = auth_real / token
            planted.mkdir()
            planted.chmod(0o700)
            secret = planted / "auth.txt"
            secret.write_text("user\nsecret\n")
            secret.chmod(0o400)
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            stopped = self.run_inner(
                "off",
                VPNCTL_STATE_DIR=str(state),
                VPNCTL_AUTH_ROOT=str(link / "authroot"),
                AUTH_ROOT=str(auth_real),
                AUTH_STAT_UID=drop_uid,
            )
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertTrue(secret.is_file())
            self.assertEqual(secret.read_text(), "user\nsecret\n")
            self.assertEqual((state / "auth.location").read_text(), token)
            self.assertNotIn("rm -f", self.sudo_log.read_text())
            self.assertIn("os.unlink", self.sudo_log.read_text())

        with self.subTest(label="place-ancestor"):
            real = self.auth_base / "place-real"
            real.mkdir()
            link = self.auth_base / "place-link"
            link.symlink_to(real, target_is_directory=True)
            result = connect(
                "place-link",
                "user nobody\n" + remote,
                MAKE_ROOT="0",
                VPNCTL_AUTH_ROOT=str(link / "authroot"),
                AUTH_ROOT=str(real),
            )
            state = self.root / "drop-place-link"
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("symlink", result.stderr)
            self.assertFalse((state / "auth.txt").exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertEqual(list(real.rglob("auth.txt")), [])

        with self.subTest(label="private-ancestor"):
            private = self.auth_base / "private-ancestor"
            private.mkdir()
            private.chmod(0o700)
            hidden = private / "auth"
            hidden.mkdir()
            hidden.chmod(0o711)
            result = connect(
                "private",
                "user nobody\n" + remote,
                MAKE_ROOT="0",
                VPNCTL_AUTH_ROOT=str(hidden),
                AUTH_ROOT=str(hidden),
            )
            state = self.root / "drop-private"
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("traversable", result.stderr)
            self.assertFalse((state / "auth.txt").exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertEqual(list(hidden.iterdir()), [])

        with self.subTest(label="stale-root"):
            state = self.root / "drop-stale"
            state.mkdir()
            state.chmod(0o700)
            missing = self.auth_base / "stale-missing"
            old = "e" * 32
            (state / "auth.location").write_text(old)
            (state / "auth.location").chmod(0o600)
            (state / "auth.root").write_bytes(str(missing).encode())
            (state / "auth.root").chmod(0o600)
            if up.exists():
                up.unlink()
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            result = self.run_inner(
                "on",
                VPNCTL_STATE_DIR=str(state),
                IP_UP_FILE=str(up),
                VPN_USERNAME="user",
                VPN_PASSWORD="secret",
                VPN_OVPN="user nobody\n" + remote,
                VPNCTL_AUTH_ROOT=str(missing),
                AUTH_ROOT=str(missing),
                AUTH_STAT_UID=drop_uid,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(missing.is_dir(), result.stderr)
            new = (state / "auth.location").read_text()
            self.assertRegex(new, r"^[0-9a-f]{32}$")
            self.assertNotEqual(new, old)
            self.assertEqual((state / "auth.root").read_bytes(), str(missing).encode())
            self.assertFalse((state / "auth.txt").exists())
            self.assertTrue((missing / new / "auth.txt").is_file())

        with self.subTest(label="delete-script"):
            text = INNER.read_text()
            marker = "sudo -n python3 -c '\nimport os, sys\nparent, token = sys.argv[1], sys.argv[2]\n"
            start = text.index(marker) + len("sudo -n python3 -c '")
            delete_code = compile(text[start:text.index("\n'", start)], "delete", "exec")
            walk_marker = "sudo -n python3 -c '\n# walk-auth-root\n"
            walk_start = text.index(walk_marker) + len("sudo -n python3 -c '")
            walk_code = compile(text[walk_start:text.index("\n'", walk_start)], "walk", "exec")

            def invoke(code, args):
                old = sys.argv
                sys.argv = ["script", *args]
                try:
                    try:
                        exec(code, {})
                    except SystemExit as exc:
                        return 0 if exc.code in (None, 0) else exc.code
                    return 0
                finally:
                    sys.argv = old

            missing_root = self.root / "script-missing"
            self.assertEqual(invoke(delete_code, [str(missing_root), "ab" * 16]), 0)
            present = self.root / "script-present"
            present.mkdir()
            present.chmod(0o711)
            token = "ab" * 16
            planted = present / token
            planted.mkdir()
            planted.chmod(0o700)
            secret = planted / "auth.txt"
            secret.write_text("user\nsecret\n")
            self.assertEqual(invoke(delete_code, [str(present), token]), 0)
            self.assertFalse(secret.exists())
            self.assertFalse(planted.exists())
            linked_real = self.root / "script-real"
            linked_real.mkdir()
            linked = self.root / "script-link"
            linked.symlink_to(linked_real, target_is_directory=True)
            kept = linked_real / "authroot" / token
            kept.parent.mkdir()
            kept.mkdir()
            kept_file = kept / "auth.txt"
            kept_file.write_text("user\nsecret\n")
            self.assertEqual(invoke(delete_code, [str(linked / "authroot"), token]), 1)
            self.assertEqual(kept_file.read_text(), "user\nsecret\n")
            walk_body = text[walk_start:text.index("\n'", walk_start)]
            self.assertNotIn("os.unlink", walk_body)
            import pwd
            me_name = pwd.getpwuid(os.getuid()).pw_name
            src = self.root / "script-src"
            src.write_bytes(b"user\nsecret\n")
            self.assertEqual(
                invoke(
                    walk_code,
                    [str(linked / "authroot"), token, str(src), str(os.getuid()), me_name, ""],
                ),
                1,
            )
            self.assertEqual(kept_file.read_text(), "user\nsecret\n")
            self.assertEqual(list(linked_real.rglob("auth.txt")), [kept_file])
            private = self.auth_base / "script-private"
            private.mkdir()
            private.chmod(0o700)
            self.assertEqual(
                invoke(
                    walk_code,
                    [str(private / "auth"), token, str(src), drop_uid, "nobody", ""],
                ),
                1,
            )
            self.assertFalse((private / "auth").exists())
            created = self.auth_base / "script-created"
            new_token = "cd" * 16
            self.assertEqual(
                invoke(
                    walk_code,
                    [str(created), new_token, str(src), str(os.getuid()), me_name, ""],
                ),
                0,
            )
            self.assertEqual(stat.S_IMODE(created.stat().st_mode), 0o711)
            placed_dir = created / new_token
            self.assertEqual(stat.S_IMODE(placed_dir.stat().st_mode), 0o700)
            placed_file = placed_dir / "auth.txt"
            self.assertEqual(stat.S_IMODE(placed_file.stat().st_mode), 0o400)
            self.assertEqual(placed_file.read_bytes(), b"user\nsecret\n")
            self.assertNotIn("os.unlink", walk_body)
            self.assertNotIn("getgrouplist", walk_body)
            owned = self.auth_base / "script-owned"
            owned.mkdir()
            owned.chmod(0o700)
            owned_token = "ef" * 16
            self.assertEqual(
                invoke(
                    walk_code,
                    [str(owned), owned_token, str(src), str(os.getuid()), me_name, ""],
                ),
                0,
            )
            self.assertTrue((owned / owned_token / "auth.txt").is_file())
            import contextlib
            import grp
            import io
            blocked = self.auth_base / "script-suppl"
            blocked.mkdir()
            os.chown(blocked, -1, os.getgid())
            blocked.chmod(0o710)
            self.assertEqual(blocked.stat().st_gid, os.getgid())
            self.assertNotEqual(blocked.stat().st_gid, 0)
            original_groups = os.getgrouplist

            def fake_getgrouplist(_name, _gid):
                return [blocked.stat().st_gid]

            os.getgrouplist = fake_getgrouplist
            try:
                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf):
                    blocked_rc = invoke(
                        walk_code,
                        [str(blocked), token, str(src), drop_uid, "nobody", ""],
                    )
            finally:
                os.getgrouplist = original_groups
            self.assertEqual(blocked_rc, 1)
            self.assertIn("traversable", err_buf.getvalue())
            self.assertFalse((blocked / token).exists())
            matched = self.auth_base / "script-profile-group"
            matched.mkdir()
            os.chown(matched, -1, os.getgid())
            matched.chmod(0o710)
            self.assertEqual(matched.stat().st_gid, os.getgid())
            profile_group = grp.getgrgid(matched.stat().st_gid).gr_name
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                matched_rc = invoke(
                    walk_code,
                    [str(matched), token, str(src), drop_uid, "nobody", profile_group],
                )
            self.assertEqual(matched_rc, 1)
            self.assertIn("profile user", err_buf.getvalue())
            self.assertNotIn("traversable", err_buf.getvalue())
            self.assertFalse((matched / token).exists())

        with self.subTest(label="delete-fails"):
            state = self.root / "drop-delfail"
            auth_root = self.root / "root-delfail"
            state.mkdir()
            state.chmod(0o700)
            auth_root.mkdir()
            auth_root.chmod(0o711)
            token = "d" * 32
            planted = auth_root / token
            planted.mkdir()
            planted.chmod(0o700)
            secret = planted / "auth.txt"
            secret.write_text("user\nsecret\n")
            secret.chmod(0o400)
            (state / "auth.location").write_text(token)
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            stopped = self.run_inner(
                "off",
                VPNCTL_STATE_DIR=str(state),
                VPNCTL_AUTH_ROOT=str(auth_root),
                AUTH_ROOT=str(auth_root),
                AUTH_STAT_UID=drop_uid,
                AUTH_DELETE_FAIL="1",
            )
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertTrue(secret.is_file())
            self.assertEqual((state / "auth.location").read_text(), token)

        def plant_off(label: str, mode: int) -> tuple[Path, Path, Path]:
            custom = self.auth_base / label
            custom.mkdir()
            custom.chmod(0o711)
            planted_token = "f" * 32 if mode == 0o600 else "9" * 32
            planted_dir = custom / planted_token
            planted_dir.mkdir()
            planted_dir.chmod(0o700)
            planted_secret = planted_dir / "auth.txt"
            planted_secret.write_text("user\nsecret\n")
            planted_secret.chmod(0o400)
            planted_state = self.root / f"drop-{label}"
            planted_state.mkdir()
            planted_state.chmod(0o700)
            (planted_state / "auth.location").write_text(planted_token)
            (planted_state / "auth.location").chmod(0o600)
            return custom, planted_secret, planted_state

        with self.subTest(label="creds-root"):
            custom, secret, state = plant_off("creds-auth", 0o600)
            config = self.root / "vpnctl-config"
            config.mkdir()
            config.chmod(0o700)
            marker = self.root / "creds-sourced"
            creds = config / "credentials.env"
            creds.write_text(
                "VPN_USERNAME=user\n"
                "VPN_PASSWORD=secret\n"
                "VPN_OVPN=client\n"
                f"VPNCTL_AUTH_ROOT={custom}\n"
                f"touch {marker}\n"
            )
            creds.chmod(0o600)
            if up.exists():
                up.unlink()
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            stopped = self.run_wrapper(
                "off",
                VPNCTL_STATE_DIR=str(state),
                VPNCTL_CONFIG_DIR=str(config),
                IP_UP_FILE=str(up),
            )
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertFalse(marker.exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-mode"):
            custom, secret, state = plant_off("creds-mode", 0o644)
            config = self.root / "vpnctl-config-mode"
            config.mkdir()
            config.chmod(0o700)
            creds = config / "credentials.env"
            creds.write_text(
                "VPN_USERNAME=user\n"
                "VPN_PASSWORD=secret\n"
                "VPN_OVPN=client\n"
                f"VPNCTL_AUTH_ROOT={custom}\n"
            )
            creds.chmod(0o644)
            if up.exists():
                up.unlink()
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            stopped = self.run_wrapper(
                "off",
                VPNCTL_STATE_DIR=str(state),
                VPNCTL_CONFIG_DIR=str(config),
                IP_UP_FILE=str(up),
            )
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertTrue(secret.is_file())
            self.assertEqual((state / "auth.location").read_text(), "9" * 32)
            self.assertFalse(self.sudo_log.exists())

        def write_creds(path: Path, _root: Path, *, root_line: str, secrets: bool) -> None:
            lines = []
            if secrets:
                lines.extend(
                    [
                        "VPN_USERNAME=user",
                        "VPN_PASSWORD=secret",
                        "VPN_OVPN=client",
                    ]
                )
            lines.append(root_line)
            path.write_text("\n".join(lines) + "\n")
            path.chmod(0o600)

        def run_off(state: Path, config: Path, **extra: str) -> subprocess.CompletedProcess[str]:
            if up.exists():
                up.unlink()
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            return self.run_wrapper(
                "off",
                VPNCTL_STATE_DIR=str(state),
                VPNCTL_CONFIG_DIR=str(config),
                IP_UP_FILE=str(up),
                **extra,
            )

        with self.subTest(label="creds-env-fallthrough"):
            custom, secret, state = plant_off("creds-fall", 0o600)
            config = self.root / "vpnctl-config-fall"
            config.mkdir()
            config.chmod(0o700)
            marker = self.root / "fall-sourced"
            envf = self.root / "partial.env"
            envf.write_text(f"VPN_USERNAME=only\ntouch {marker}\n")
            envf.chmod(0o600)
            write_creds(config / "credentials.env", custom, root_line=f"VPNCTL_AUTH_ROOT={custom}", secrets=True)
            stopped = run_off(state, config, ENV_FILE=str(envf))
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertFalse(marker.exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-env-overlay"):
            first, first_secret, state = plant_off("creds-overlay-a", 0o600)
            second, second_secret, _ignored = plant_off("creds-overlay-b", 0o600)
            config = self.root / "vpnctl-config-overlay"
            config.mkdir()
            config.chmod(0o700)
            envf = self.root / "overlay.env"
            envf.write_text(f"VPN_USERNAME=only\nVPNCTL_AUTH_ROOT={first}\n")
            envf.chmod(0o600)
            write_creds(
                config / "credentials.env",
                second,
                root_line=f"VPNCTL_AUTH_ROOT={second}",
                secrets=True,
            )
            stopped = run_off(state, config, ENV_FILE=str(envf))
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertTrue(first_secret.is_file())
            self.assertFalse(second_secret.exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-env-wins"):
            first, first_secret, state = plant_off("creds-wins-a", 0o600)
            second, second_secret, _ignored = plant_off("creds-wins-b", 0o600)
            config = self.root / "vpnctl-config-wins"
            config.mkdir()
            config.chmod(0o700)
            envf = self.root / "wins.env"
            write_creds(envf, first, root_line=f"VPNCTL_AUTH_ROOT={first}", secrets=True)
            write_creds(
                config / "credentials.env",
                second,
                root_line=f"VPNCTL_AUTH_ROOT={second}",
                secrets=True,
            )
            stopped = run_off(state, config, ENV_FILE=str(envf))
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(first_secret.exists())
            self.assertTrue(second_secret.is_file())
            self.assertFalse((state / "auth.location").exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-expand"):
            custom, secret, state = plant_off("creds-expand", 0o600)
            decoy = self.auth_base / "creds-expand-decoy"
            decoy.mkdir()
            decoy.chmod(0o711)
            decoy_dir = decoy / ("b" * 32)
            decoy_dir.mkdir()
            decoy_dir.chmod(0o700)
            decoy_secret = decoy_dir / "auth.txt"
            decoy_secret.write_text("user\nsecret\n")
            decoy_secret.chmod(0o400)
            config = self.root / "vpnctl-config-expand"
            config.mkdir()
            config.chmod(0o700)
            envf = self.root / "expand.env"
            write_creds(
                envf,
                custom,
                root_line='VPNCTL_AUTH_ROOT="$VPNCTL_ROOT_FOR_OFF"',
                secrets=True,
            )
            write_creds(
                config / "credentials.env",
                decoy,
                root_line=f"VPNCTL_AUTH_ROOT={decoy}",
                secrets=True,
            )
            stopped = run_off(
                state,
                config,
                ENV_FILE=str(envf),
                VPNCTL_ROOT_FOR_OFF=str(custom),
            )
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertTrue(decoy_secret.is_file())
            self.assertFalse((state / "auth.location").exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-single"):
            custom, secret, state = plant_off("creds-single", 0o600)
            config = self.root / "vpnctl-config-single"
            config.mkdir()
            config.chmod(0o700)
            write_creds(
                config / "credentials.env",
                custom,
                root_line=f"VPNCTL_AUTH_ROOT='{custom}'",
                secrets=True,
            )
            stopped = run_off(state, config)
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-expand-relative"):
            custom, secret, state = plant_off("creds-rel", 0o600)
            config = self.root / "vpnctl-config-rel"
            config.mkdir()
            config.chmod(0o700)
            write_creds(
                config / "credentials.env",
                custom,
                root_line='VPNCTL_AUTH_ROOT="$VPNCTL_ROOT_FOR_OFF"',
                secrets=True,
            )
            stopped = run_off(state, config, VPNCTL_ROOT_FOR_OFF="relative/auth")
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertTrue(secret.is_file())
            self.assertEqual((state / "auth.location").read_text(), "f" * 32)
            self.assertFalse(self.sudo_log.exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-quoted-literal"):
            custom, secret, state = plant_off("creds-dquote", 0o600)
            root_line = 'VPNCTL_AUTH_ROOT="' + str(custom) + '"'
            config = self.root / "vpnctl-config-dquote"
            config.mkdir()
            config.chmod(0o700)
            write_creds(
                config / "credentials.env",
                custom,
                root_line=root_line,
                secrets=True,
            )
            stopped = run_off(state, config)
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertFalse((state / "auth.location").exists())

        with self.subTest(label="creds-symlink"):
            custom, secret, state = plant_off("creds-symlink", 0o600)
            config = self.root / "vpnctl-config-symlink"
            config.mkdir()
            config.chmod(0o700)
            real = self.root / "real-creds.env"
            write_creds(real, custom, root_line=f"VPNCTL_AUTH_ROOT={custom}", secrets=True)
            (config / "credentials.env").symlink_to(real)
            stopped = run_off(state, config)
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertTrue(secret.is_file())
            self.assertEqual((state / "auth.location").read_text(), "f" * 32)
            self.assertFalse(self.sudo_log.exists())

        with self.subTest(label="creds-env-partial"):
            first, first_secret, state = plant_off("creds-partial-a", 0o600)
            second, second_secret, _ignored = plant_off("creds-partial-b", 0o600)
            config = self.root / "vpnctl-config-partial"
            config.mkdir()
            config.chmod(0o700)
            marker = self.root / "partial-sourced"
            envf = self.root / "partial.env"
            envf.write_text(
                "VPN_OVPN=client\n"
                f"VPNCTL_AUTH_ROOT={first}\n"
                f"touch {marker}\n"
            )
            envf.chmod(0o600)
            write_creds(
                config / "credentials.env",
                second,
                root_line=f"VPNCTL_AUTH_ROOT={second}",
                secrets=True,
            )
            stopped = run_off(
                state,
                config,
                ENV_FILE=str(envf),
                VPN_USERNAME="user",
                VPN_PASSWORD="secret-partial",
            )
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(first_secret.exists())
            self.assertTrue(second_secret.is_file())
            self.assertFalse((state / "auth.location").exists())
            self.assertFalse(marker.exists())
            self.assertNotIn("secret-partial", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-prior-var"):
            custom, secret, state = plant_off("creds-prior", 0o600)
            config = self.root / "vpnctl-config-prior"
            config.mkdir()
            config.chmod(0o700)
            creds = config / "credentials.env"
            creds.write_text(
                "VPN_USERNAME=user\n"
                "VPN_PASSWORD=secret\n"
                "VPN_OVPN=client\n"
                f"SOME_DIR={custom}\n"
                'VPNCTL_AUTH_ROOT="$SOME_DIR"\n'
            )
            creds.chmod(0o600)
            stopped = run_off(state, config)
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-multiline-ovpn"):
            real, real_secret, state = plant_off("creds-ml-real", 0o600)
            _wrong, wrong_secret, _ignored = plant_off("creds-ml-wrong", 0o600)
            config = self.root / "vpnctl-config-ml"
            config.mkdir()
            config.chmod(0o700)
            creds = config / "credentials.env"
            creds.write_text(
                "VPN_USERNAME=user\n"
                "VPN_PASSWORD=secret\n"
                'VPN_OVPN="client\n'
                f"VPNCTL_AUTH_ROOT={_wrong}\n"
                'remote vpn.example 1194"\n'
                f"VPNCTL_AUTH_ROOT={real}\n"
            )
            creds.chmod(0o600)
            stopped = run_off(state, config)
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(real_secret.exists())
            self.assertTrue(wrong_secret.is_file())
            self.assertFalse((state / "auth.location").exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-fifo"):
            _custom, secret, state = plant_off("creds-fifo", 0o600)
            config = self.root / "vpnctl-config-fifo"
            config.mkdir()
            config.chmod(0o700)
            fifo = config / "credentials.env"
            os.mkfifo(fifo, 0o600)
            fifo.chmod(0o600)
            if up.exists():
                up.unlink()
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            try:
                stopped = subprocess.run(
                    [self.bash, str(WRAPPER), "off"],
                    cwd=self.work,
                    env=self.env(
                        VPNCTL_STATE_DIR=str(state),
                        VPNCTL_CONFIG_DIR=str(config),
                        IP_UP_FILE=str(up),
                    ),
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                self.fail("off hung on a fifo credentials file")
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertTrue(secret.is_file())
            self.assertEqual((state / "auth.location").read_text(), "f" * 32)
            self.assertFalse(self.sudo_log.exists())

        with self.subTest(label="creds-mixed-quotes"):
            custom, secret, state = plant_off("creds-mixed", 0o600)
            config = self.root / "vpnctl-config-mixed"
            config.mkdir()
            config.chmod(0o700)
            root_line = "VPNCTL_AUTH_ROOT=" + str(custom.parent) + '/"' + custom.name + '"'
            write_creds(
                config / "credentials.env",
                custom,
                root_line=root_line,
                secrets=True,
            )
            stopped = run_off(state, config)
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-trailing-lf"):
            custom, secret, state = plant_off("creds-trail", 0o600)
            config = self.root / "vpnctl-config-trail"
            config.mkdir()
            config.chmod(0o700)
            creds = config / "credentials.env"
            creds.write_text(
                "VPN_USERNAME=user\n"
                "VPN_PASSWORD=secret\n"
                "VPN_OVPN=client\n"
                "VPNCTL_AUTH_ROOT=$'" + str(custom) + "\\n'\n"
            )
            creds.chmod(0o600)
            stopped = run_off(state, config)
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertTrue(secret.is_file())
            self.assertEqual((state / "auth.location").read_text(), "f" * 32)
            self.assertFalse(self.sudo_log.exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-earlier-root"):
            custom, secret, state = plant_off("creds-earlier", 0o600)
            config = self.root / "vpnctl-config-earlier"
            config.mkdir()
            config.chmod(0o700)
            creds = config / "credentials.env"
            creds.write_text(
                "VPN_USERNAME=user\n"
                "VPN_PASSWORD=secret\n"
                "VPN_OVPN=client\n"
                f"VPNCTL_AUTH_ROOT={custom}\n"
                'VPNCTL_AUTH_ROOT="$VPNCTL_AUTH_ROOT"\n'
            )
            creds.chmod(0o600)
            stopped = run_off(state, config)
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-cross-file-helper"):
            custom, secret, state = plant_off("creds-cross", 0o600)
            config = self.root / "vpnctl-config-cross"
            config.mkdir()
            config.chmod(0o700)
            envf = self.root / "cross.env"
            envf.write_text("VPN_USERNAME=only\n" + f"SOME_DIR={custom}\n")
            envf.chmod(0o600)
            write_creds(
                config / "credentials.env",
                custom,
                root_line='VPNCTL_AUTH_ROOT="$SOME_DIR"',
                secrets=True,
            )
            stopped = run_off(state, config, ENV_FILE=str(envf))
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-redir-root"):
            custom, secret, state = plant_off("creds-redir", 0o600)
            config = self.root / "vpnctl-config-redir"
            config.mkdir()
            config.chmod(0o700)
            marker = self.root / "redir-marker"
            creds = config / "credentials.env"
            creds.write_text(
                "VPN_USERNAME=user\n"
                "VPN_PASSWORD=secret\n"
                "VPN_OVPN=client\n"
                "VPNCTL_AUTH_ROOT=" + str(custom) + ">" + str(marker) + "\n"
            )
            creds.chmod(0o600)
            stopped = run_off(state, config)
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertTrue(secret.is_file())
            self.assertEqual((state / "auth.location").read_text(), "f" * 32)
            self.assertFalse(marker.exists())
            self.assertFalse(self.sudo_log.exists())

        with self.subTest(label="creds-redir-helper"):
            custom, secret, state = plant_off("creds-redir-helper", 0o600)
            config = self.root / "vpnctl-config-redir-helper"
            config.mkdir()
            config.chmod(0o700)
            marker = self.root / "redir-helper-marker"
            creds = config / "credentials.env"
            creds.write_text(
                "VPN_USERNAME=user\n"
                "VPN_PASSWORD=secret\n"
                "VPN_OVPN=client\n"
                "SOME_DIR=" + str(custom) + ">" + str(marker) + "\n"
                'VPNCTL_AUTH_ROOT="$SOME_DIR"\n'
            )
            creds.chmod(0o600)
            stopped = run_off(state, config)
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertTrue(secret.is_file())
            self.assertEqual((state / "auth.location").read_text(), "f" * 32)
            self.assertFalse(marker.exists())
            self.assertFalse(self.sudo_log.exists())

        secret_defaults = (
            ("pass-colon", "VPN_PASSWORD", ":-"),
            ("pass-dash", "VPN_PASSWORD", "-"),
            ("user-colon", "VPN_USERNAME", ":-"),
            ("ovpn-colon", "VPN_OVPN", ":-"),
            ("b64-colon", "VPN_CONFIG_BASE64", ":-"),
        )
        for suffix, secret_name, operator in secret_defaults:
            with self.subTest(label="creds-secret-default-" + suffix):
                custom, secret, state = plant_off("creds-secret-" + suffix, 0o600)
                config = self.root / ("vpnctl-config-secret-" + suffix)
                config.mkdir()
                config.chmod(0o700)
                root_line = (
                    "VPNCTL_AUTH_ROOT=${"
                    + secret_name
                    + operator
                    + "/vpnctl-off-rejected}"
                )
                write_creds(
                    config / "credentials.env",
                    custom,
                    root_line=root_line,
                    secrets=True,
                )
                stopped = run_off(state, config)
                self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
                self.assertTrue(secret.is_file())
                self.assertEqual((state / "auth.location").read_text(), "f" * 32)
                self.assertFalse(self.sudo_log.exists())
                self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-root-changed"):
            state = self.root / "drop-root-changed"
            state.mkdir()
            state.chmod(0o700)
            root_a = self.auth_base / "root-changed-a"
            root_b = self.auth_base / "root-changed-b"
            root_a.mkdir()
            root_a.chmod(0o711)
            root_b.mkdir()
            root_b.chmod(0o711)
            token = "a" * 32
            planted = root_a / token
            planted.mkdir()
            planted.chmod(0o700)
            secret = planted / "auth.txt"
            secret.write_text("user\nsecret\n")
            secret.chmod(0o400)
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            (state / "auth.root").write_bytes(str(root_a).encode())
            (state / "auth.root").chmod(0o600)
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            stopped = self.run_inner(
                "off",
                VPNCTL_STATE_DIR=str(state),
                IP_UP_FILE=str(up),
                VPNCTL_AUTH_ROOT=str(root_b),
                AUTH_ROOT=str(root_b),
            )
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertTrue(secret.is_file())
            self.assertEqual(secret.read_text(), "user\nsecret\n")
            self.assertEqual((state / "auth.location").read_text(), token)
            self.assertEqual((state / "auth.root").read_bytes(), str(root_a).encode())
            self.assertFalse(self.sudo_log.exists())

        with self.subTest(label="root-changed-pid"):
            state = self.root / "drop-root-changed-pid"
            state.mkdir()
            state.chmod(0o700)
            root_a = self.auth_base / "root-changed-pid-a"
            root_b = self.auth_base / "root-changed-pid-b"
            root_a.mkdir()
            root_a.chmod(0o711)
            root_b.mkdir()
            root_b.chmod(0o711)
            token = "b" * 32
            planted = root_a / token
            planted.mkdir()
            planted.chmod(0o700)
            secret = planted / "auth.txt"
            secret.write_text("user\nsecret\n")
            secret.chmod(0o400)
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            (state / "auth.root").write_bytes(str(root_a).encode())
            (state / "auth.root").chmod(0o600)
            (state / "auth.txt").write_text("user\nsecret\n")
            (state / "auth.txt").chmod(0o600)
            (state / "client.ovpn").write_text("dev tun\n")
            (state / "client.ovpn").chmod(0o600)
            sleeper = subprocess.Popen(["/bin/sleep", "30"])
            self.addCleanup(self.stop, sleeper)
            (state / "openvpn.pid").write_text(str(sleeper.pid))
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            stopped = self.run_inner(
                "off",
                VPNCTL_STATE_DIR=str(state),
                IP_UP_FILE=str(up),
                VPNCTL_AUTH_ROOT=str(root_b),
                AUTH_ROOT=str(root_b),
            )
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertTrue(secret.is_file())
            self.assertEqual(secret.read_text(), "user\nsecret\n")
            self.assertEqual((state / "auth.location").read_text(), token)
            self.assertEqual((state / "auth.root").read_bytes(), str(root_a).encode())
            self.assertEqual((state / "auth.txt").read_text(), "user\nsecret\n")
            self.assertEqual((state / "client.ovpn").read_text(), "dev tun\n")
            self.assertEqual((state / "openvpn.pid").read_text(), str(sleeper.pid))
            self.assertIsNone(sleeper.poll())
            self.assertFalse(self.sudo_log.exists())
            self.assert_no_kill()

        with self.subTest(label="root-match-pid"):
            state = self.root / "drop-root-match-pid"
            state.mkdir()
            state.chmod(0o700)
            root_a = self.auth_base / "root-match-pid"
            root_a.mkdir()
            root_a.chmod(0o711)
            token = "c" * 32
            planted = root_a / token
            planted.mkdir()
            planted.chmod(0o700)
            secret = planted / "auth.txt"
            secret.write_text("user\nsecret\n")
            secret.chmod(0o400)
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            (state / "auth.root").write_bytes(str(root_a).encode())
            (state / "auth.root").chmod(0o600)
            (state / "client.ovpn").write_text("dev tun\n")
            sleeper = subprocess.Popen(["/bin/sleep", "30"])
            self.addCleanup(self.stop, sleeper)
            (state / "openvpn.pid").write_text(str(sleeper.pid))
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            stopped = self.run_inner(
                "off",
                VPNCTL_STATE_DIR=str(state),
                IP_UP_FILE=str(up),
                VPNCTL_AUTH_ROOT=str(root_a),
                AUTH_ROOT=str(root_a),
            )
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertIn("not signaling", stopped.stderr)
            self.assertIsNone(sleeper.poll())
            self.assert_no_kill()
            self.assertFalse(secret.exists())
            self.assertFalse((state / "client.ovpn").exists())
            self.assertFalse((state / "openvpn.pid").exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertFalse((state / "auth.root").exists())
            self.assertTrue(self.sudo_log.exists())

        with self.subTest(label="root-nul-pid"):
            state = self.root / "drop-root-nul-pid"
            state.mkdir()
            state.chmod(0o700)
            root_a = self.auth_base / "root-nul-pid"
            root_a.mkdir()
            root_a.chmod(0o711)
            token = "d" * 32
            planted = root_a / token
            planted.mkdir()
            planted.chmod(0o700)
            secret = planted / "auth.txt"
            secret.write_text("user\nsecret\n")
            secret.chmod(0o400)
            record = str(root_a).encode() + b"\0extra"
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            (state / "auth.root").write_bytes(record)
            (state / "auth.root").chmod(0o600)
            (state / "auth.txt").write_text("user\nsecret\n")
            (state / "auth.txt").chmod(0o600)
            (state / "client.ovpn").write_text("dev tun\n")
            (state / "client.ovpn").chmod(0o600)
            sleeper = subprocess.Popen(["/bin/sleep", "30"])
            self.addCleanup(self.stop, sleeper)
            (state / "openvpn.pid").write_text(str(sleeper.pid))
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            stopped = self.run_inner(
                "off",
                VPNCTL_STATE_DIR=str(state),
                IP_UP_FILE=str(up),
                VPNCTL_AUTH_ROOT=str(root_a),
                AUTH_ROOT=str(root_a),
            )
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertTrue(secret.is_file())
            self.assertEqual((state / "auth.root").read_bytes(), record)
            self.assertEqual((state / "auth.location").read_text(), token)
            self.assertEqual((state / "auth.txt").read_text(), "user\nsecret\n")
            self.assertEqual((state / "client.ovpn").read_text(), "dev tun\n")
            self.assertEqual((state / "openvpn.pid").read_text(), str(sleeper.pid))
            self.assertIsNone(sleeper.poll())
            self.assertFalse(self.sudo_log.exists())
            self.assert_no_kill()

        with self.subTest(label="root-lf-pid"):
            state = self.root / "drop-root-lf-pid"
            state.mkdir()
            state.chmod(0o700)
            root_a = self.auth_base / "root-lf-pid"
            root_a.mkdir()
            root_a.chmod(0o711)
            token = "d" * 32
            planted = root_a / token
            planted.mkdir()
            planted.chmod(0o700)
            secret = planted / "auth.txt"
            secret.write_text("user\nsecret\n")
            secret.chmod(0o400)
            record = str(root_a).encode()
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            (state / "auth.root").write_bytes(record)
            (state / "auth.root").chmod(0o600)
            (state / "auth.txt").write_text("user\nsecret\n")
            (state / "auth.txt").chmod(0o600)
            (state / "client.ovpn").write_text("dev tun\n")
            (state / "client.ovpn").chmod(0o600)
            sleeper = subprocess.Popen(["/bin/sleep", "30"])
            self.addCleanup(self.stop, sleeper)
            (state / "openvpn.pid").write_text(str(sleeper.pid))
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            stopped = self.run_wrapper(
                "off",
                VPNCTL_STATE_DIR=str(state),
                IP_UP_FILE=str(up),
                VPNCTL_AUTH_ROOT=str(root_a) + "\n",
                AUTH_ROOT=str(root_a),
            )
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertTrue(secret.is_file())
            self.assertEqual((state / "auth.root").read_bytes(), record)
            self.assertEqual((state / "auth.location").read_text(), token)
            self.assertEqual((state / "auth.txt").read_text(), "user\nsecret\n")
            self.assertEqual((state / "client.ovpn").read_text(), "dev tun\n")
            self.assertEqual((state / "openvpn.pid").read_text(), str(sleeper.pid))
            self.assertIsNone(sleeper.poll())
            self.assertFalse(self.sudo_log.exists())
            self.assert_no_kill()

        with self.subTest(label="creds-recorded-missing"):
            state = self.root / "drop-recorded-missing"
            state.mkdir()
            state.chmod(0o700)
            missing = self.auth_base / "recorded-missing"
            token = "e" * 32
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            (state / "auth.root").write_bytes(str(missing).encode())
            (state / "auth.root").chmod(0o600)
            if self.sudo_log.exists():
                self.sudo_log.unlink()
            stopped = self.run_inner(
                "off",
                VPNCTL_STATE_DIR=str(state),
                IP_UP_FILE=str(up),
                VPNCTL_AUTH_ROOT=str(missing),
                AUTH_ROOT=str(missing),
            )
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse((state / "auth.location").exists())
            self.assertFalse((state / "auth.root").exists())

        def plant_named(parent: Path, token: str) -> Path:
            parent.mkdir(parents=True, exist_ok=True)
            parent.chmod(0o711)
            planted_dir = parent / token
            planted_dir.mkdir()
            planted_dir.chmod(0o700)
            planted_secret = planted_dir / "auth.txt"
            planted_secret.write_text("user\nsecret\n")
            planted_secret.chmod(0o400)
            return planted_secret

        with self.subTest(label="creds-eval-once"):
            token = "f" * 32
            base = self.auth_base / "eval-once"
            one = plant_named(base / "1", token)
            two = plant_named(base / "2", token)
            state = self.root / "drop-eval-once"
            state.mkdir()
            state.chmod(0o700)
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            config = self.root / "vpnctl-config-eval-once"
            config.mkdir()
            config.chmod(0o700)
            counter = self.root / "eval-counter"
            envf = self.root / "eval-once.env"
            envf.write_text(
                "VPN_USERNAME=only\n"
                "N=$(c=$(cat "
                + str(counter)
                + " 2>/dev/null || printf 0); n=$((c+1)); printf '%s' \"$n\" > "
                + str(counter)
                + "; printf '%s' \"$n\")\n"
                "SOME_DIR="
                + str(base)
                + "/$N\n"
                "VPNCTL_AUTH_ROOT=$SOME_DIR\n"
            )
            envf.chmod(0o600)
            write_creds(
                config / "credentials.env",
                one.parent,
                root_line='VPNCTL_AUTH_ROOT="$SOME_DIR"',
                secrets=True,
            )
            stopped = run_off(state, config, ENV_FILE=str(envf))
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(one.exists())
            self.assertTrue(two.is_file())
            self.assertEqual(counter.read_text(), "1")
            self.assertFalse((state / "auth.location").exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        for empty_label, empty_value in (
            ("creds-empty-dquote", 'VPN_PASSWORD=""'),
            ("creds-empty-squote", "VPN_PASSWORD=''"),
        ):
            with self.subTest(label=empty_label):
                token = "f" * 32
                root_a = self.auth_base / (empty_label + "-a")
                root_b = self.auth_base / (empty_label + "-b")
                secret_a = plant_named(root_a, token)
                secret_b = plant_named(root_b, token)
                state = self.root / ("drop-" + empty_label)
                state.mkdir()
                state.chmod(0o700)
                (state / "auth.location").write_text(token)
                (state / "auth.location").chmod(0o600)
                config = self.root / ("vpnctl-config-" + empty_label)
                config.mkdir()
                config.chmod(0o700)
                envf = self.root / (empty_label + ".env")
                envf.write_text(empty_value + "\n" + f"VPNCTL_AUTH_ROOT={root_a}\n")
                envf.chmod(0o600)
                write_creds(
                    config / "credentials.env",
                    root_b,
                    root_line=f"VPNCTL_AUTH_ROOT={root_b}",
                    secrets=True,
                )
                stopped = run_off(
                    state,
                    config,
                    ENV_FILE=str(envf),
                    VPN_USERNAME="user",
                    VPN_OVPN="client",
                )
                self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
                self.assertTrue(secret_a.is_file())
                self.assertFalse(secret_b.exists())
                self.assertFalse((state / "auth.location").exists())
                self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        for locale in ("C.UTF-8", "C"):
            with self.subTest(label="creds-utf8-" + locale):
                token = "f" * 32
                custom = self.auth_base / ("utf8-" + locale) / "caf\u00e9"
                secret = plant_named(custom, token)
                state = self.root / ("drop-utf8-" + locale)
                state.mkdir()
                state.chmod(0o700)
                (state / "auth.location").write_text(token)
                (state / "auth.location").chmod(0o600)
                config = self.root / ("vpnctl-config-utf8-" + locale)
                config.mkdir()
                config.chmod(0o700)
                write_creds(
                    config / "credentials.env",
                    custom,
                    root_line="VPNCTL_AUTH_ROOT=" + str(custom),
                    secrets=True,
                )
                stopped = run_off(
                    state,
                    config,
                    LC_ALL=locale,
                    LANG=locale,
                )
                self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
                self.assertFalse(secret.exists())
                self.assertFalse((state / "auth.location").exists())

        with self.subTest(label="creds-quoted-skip"):
            token = "f" * 32
            real = self.auth_base / "quoted-skip-real"
            wrong = self.auth_base / "quoted-skip-wrong"
            real_secret = plant_named(real, token)
            wrong_secret = plant_named(wrong, token)
            state = self.root / "drop-quoted-skip"
            state.mkdir()
            state.chmod(0o700)
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            config = self.root / "vpnctl-config-quoted-skip"
            config.mkdir()
            config.chmod(0o700)
            marker = self.root / "quoted-skip-marker"
            creds = config / "credentials.env"
            creds.write_text(
                "VPN_USERNAME=user\n"
                "VPN_PASSWORD=secret\n"
                "VPN_OVPN=client\n"
                f"touch {marker}\n"
                "echo \"start\n"
                f"VPNCTL_AUTH_ROOT={wrong}\n"
                "end\"\n"
                f"VPNCTL_AUTH_ROOT={real}\n"
            )
            creds.chmod(0o600)
            stopped = run_off(state, config)
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(real_secret.exists())
            self.assertTrue(wrong_secret.is_file())
            self.assertFalse(marker.exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-comment-quote"):
            token = "f" * 32
            real = self.auth_base / "comment-quote-real"
            secret = plant_named(real, token)
            state = self.root / "drop-comment-quote"
            state.mkdir()
            state.chmod(0o700)
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            config = self.root / "vpnctl-config-comment-quote"
            config.mkdir()
            config.chmod(0o700)
            creds = config / "credentials.env"
            creds.write_text(
                "VPN_USERNAME=user\n"
                "VPN_PASSWORD=secret\n"
                "VPN_OVPN=client\n"
                "echo foo # \"comment\n"
                f"VPNCTL_AUTH_ROOT={real}\n"
            )
            creds.chmod(0o600)
            stopped = run_off(state, config)
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertFalse((state / "auth.location").exists())

        def plant_arith(label: str) -> tuple[Path, Path, Path]:
            token = "f" * 32
            parent = self.auth_base / label
            chosen = parent / "0"
            secret = plant_named(chosen, token)
            state = self.root / ("drop-" + label)
            state.mkdir()
            state.chmod(0o700)
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            return parent, secret, state

        arith_forms = (
            ("arith-paren", "VPNCTL_AUTH_ROOT={parent}/$((VPN_PASSWORD))"),
            ("arith-plus", "VPNCTL_AUTH_ROOT={parent}/$((VPN_PASSWORD+0))"),
            ("arith-bracket", "VPNCTL_AUTH_ROOT={parent}/$[VPN_PASSWORD]"),
            ("arith-user", "VPNCTL_AUTH_ROOT={parent}/$((VPN_USERNAME))"),
            ("arith-ovpn", "VPNCTL_AUTH_ROOT={parent}/$((VPN_OVPN))"),
            ("arith-b64", "VPNCTL_AUTH_ROOT={parent}/$((VPN_CONFIG_BASE64))"),
            (
                "arith-helper",
                "SOME_DIR={parent}/$((VPN_PASSWORD))\n"
                'VPNCTL_AUTH_ROOT="$SOME_DIR"',
            ),
        )
        for arith_label, arith_line in arith_forms:
            with self.subTest(label="creds-" + arith_label):
                parent, secret, state = plant_arith(arith_label)
                config = self.root / ("vpnctl-config-" + arith_label)
                config.mkdir()
                config.chmod(0o700)
                write_creds(
                    config / "credentials.env",
                    parent,
                    root_line=arith_line.format(parent=parent),
                    secrets=True,
                )
                stopped = run_off(state, config)
                self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
                self.assertTrue(secret.is_file())
                self.assertEqual((state / "auth.location").read_text(), "f" * 32)
                self.assertFalse(self.sudo_log.exists())
                self.assertNotIn("unbound", stopped.stdout + stopped.stderr)
                self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-arith-longer"):
            token = "f" * 32
            parent = self.auth_base / "arith-longer"
            chosen = parent / "0"
            secret = plant_named(chosen, token)
            state = self.root / "drop-arith-longer"
            state.mkdir()
            state.chmod(0o700)
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            config = self.root / "vpnctl-config-arith-longer"
            config.mkdir()
            config.chmod(0o700)
            write_creds(
                config / "credentials.env",
                chosen,
                root_line=(
                    "VPN_PASSWORD2=0\n"
                    "VPNCTL_AUTH_ROOT=" + str(parent) + "/$((VPN_PASSWORD2))"
                ),
                secrets=True,
            )
            stopped = run_off(state, config)
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertFalse((state / "auth.location").exists())

        with self.subTest(label="creds-literal-secret-name"):
            token = "f" * 32
            custom = self.auth_base / "VPN_PASSWORD"
            secret = plant_named(custom, token)
            state = self.root / "drop-literal-secret-name"
            state.mkdir()
            state.chmod(0o700)
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            config = self.root / "vpnctl-config-literal-secret-name"
            config.mkdir()
            config.chmod(0o700)
            write_creds(
                config / "credentials.env",
                custom,
                root_line="VPNCTL_AUTH_ROOT=" + str(custom),
                secrets=True,
            )
            stopped = run_off(state, config)
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertFalse((state / "auth.location").exists())

        with self.subTest(label="creds-quoted-command"):
            token = "f" * 32
            real = self.auth_base / "quoted-command-real"
            secret = plant_named(real, token)
            state = self.root / "drop-quoted-command"
            state.mkdir()
            state.chmod(0o700)
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            config = self.root / "vpnctl-config-quoted-command"
            config.mkdir()
            config.chmod(0o700)
            creds = config / "credentials.env"
            creds.write_text(
                "VPN_USERNAME=user\n"
                "VPN_PASSWORD=secret\n"
                "VPN_OVPN=client\n"
                'LC_ALL=C "printf" ordinary\n'
                f"VPNCTL_AUTH_ROOT={real}\n"
            )
            creds.chmod(0o600)
            stopped = run_off(state, config)
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-replay-prefix"):
            token = "f" * 32
            real = self.auth_base / "replay-prefix-real"
            secret = plant_named(real, token)
            state = self.root / "drop-replay-prefix"
            state.mkdir()
            state.chmod(0o700)
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            (state / "auth.root").write_bytes(str(real).encode())
            (state / "auth.root").chmod(0o600)
            config = self.root / "vpnctl-config-replay-prefix"
            config.mkdir()
            config.chmod(0o700)
            creds = config / "credentials.env"
            creds.write_text(
                "VPN_USERNAME=user\n"
                "VPN_PASSWORD=secret\n"
                "VPN_OVPN=client\n"
                f"ROOT={real.parent}\n"
                'LC_ALL=C "printf" ordinary\n'
                f'VPNCTL_AUTH_ROOT="$ROOT/{real.name}"\n'
            )
            creds.chmod(0o600)
            stopped = run_off(state, config)
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertFalse((state / "auth.root").exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        tail_forms = (
            ("creds-tail-semi", "{other} ;"),
            ("creds-tail-amp", "{other} &"),
            ("creds-tail-pipe", "{other} |"),
            ("creds-tail-redir", "{other} > /dev/null"),
            ("creds-tail-fd", "{other} 2>/dev/null"),
            ("creds-tail-fd-dup", "{other} 2>&1"),
            ("creds-tail-fd-ten", "{other} 10>/dev/null"),
            ("creds-tail-fd-append", "{other} 2>>/dev/null"),
        )
        for tail_label, tail_form in tail_forms:
            with self.subTest(label=tail_label):
                token = "f" * 32
                real = self.auth_base / (tail_label + "-real")
                other = self.auth_base / (tail_label + "-other")
                secret = plant_named(real, token)
                state = self.root / ("drop-" + tail_label)
                state.mkdir()
                state.chmod(0o700)
                (state / "auth.location").write_text(token)
                (state / "auth.location").chmod(0o600)
                (state / "auth.root").write_bytes(str(real).encode())
                (state / "auth.root").chmod(0o600)
                config = self.root / ("vpnctl-config-" + tail_label)
                config.mkdir()
                config.chmod(0o700)
                creds = config / "credentials.env"
                creds.write_text(
                    "VPN_USERNAME=user\n"
                    "VPN_PASSWORD=secret\n"
                    "VPN_OVPN=client\n"
                    f"VPNCTL_AUTH_ROOT={real}\n"
                    "VPNCTL_AUTH_ROOT="
                    + tail_form.replace("{other}", str(other))
                    + "\n"
                )
                creds.chmod(0o600)
                stopped = run_off(state, config)
                self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
                self.assertIn("refusing auth root in credentials file", stopped.stderr)
                self.assertTrue(secret.is_file())
                self.assertEqual((state / "auth.location").read_text(), token)
                self.assertEqual((state / "auth.root").read_bytes(), str(real).encode())
                self.assertFalse(self.sudo_log.exists())

        digit_cmds = (
            ("creds-tail-digit-cmd", "{other} 2"),
            ("creds-tail-digit-space", "{other} 2 > /dev/null"),
        )
        for digit_label, digit_form in digit_cmds:
            with self.subTest(label=digit_label):
                token = "f" * 32
                real = self.auth_base / (digit_label + "-real")
                other = self.auth_base / (digit_label + "-other")
                secret = plant_named(real, token)
                state = self.root / ("drop-" + digit_label)
                state.mkdir()
                state.chmod(0o700)
                (state / "auth.location").write_text(token)
                (state / "auth.location").chmod(0o600)
                (state / "auth.root").write_bytes(str(real).encode())
                (state / "auth.root").chmod(0o600)
                config = self.root / ("vpnctl-config-" + digit_label)
                config.mkdir()
                config.chmod(0o700)
                creds = config / "credentials.env"
                creds.write_text(
                    "VPN_USERNAME=user\n"
                    "VPN_PASSWORD=secret\n"
                    "VPN_OVPN=client\n"
                    f"VPNCTL_AUTH_ROOT={real}\n"
                    "VPNCTL_AUTH_ROOT="
                    + digit_form.replace("{other}", str(other))
                    + "\n"
                )
                creds.chmod(0o600)
                stopped = run_off(state, config)
                self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
                self.assertFalse(secret.exists())
                self.assertFalse((state / "auth.location").exists())
                self.assertFalse((state / "auth.root").exists())
                self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        group_forms = (
            (
                "creds-group-export",
                "export VPNCTL_AUTH_ROOT={real} VPN_USERNAME=fixture\n",
            ),
            (
                "creds-group-plain",
                "VPNCTL_AUTH_ROOT={real} VPN_USERNAME=fixture\n",
            ),
            (
                "creds-group-second",
                "export VPN_USERNAME=fixture VPNCTL_AUTH_ROOT={real}\n",
            ),
            (
                "creds-group-helper",
                "ROOT={parent} VPNCTL_AUTH_ROOT=$ROOT/{name}\n",
            ),
            (
                "creds-group-cmd",
                "VPNCTL_AUTH_ROOT={other} VPN_USERNAME=fixture echo hi\n",
            ),
        )
        for group_label, group_form in group_forms:
            with self.subTest(label=group_label):
                token = "f" * 32
                real = self.auth_base / (group_label + "-real")
                other = self.auth_base / (group_label + "-other")
                secret = plant_named(real, token)
                state = self.root / ("drop-" + group_label)
                state.mkdir()
                state.chmod(0o700)
                (state / "auth.location").write_text(token)
                (state / "auth.location").chmod(0o600)
                (state / "auth.root").write_bytes(str(real).encode())
                (state / "auth.root").chmod(0o600)
                config = self.root / ("vpnctl-config-" + group_label)
                config.mkdir()
                config.chmod(0o700)
                creds = config / "credentials.env"
                # A command after the group keeps the earlier root. The
                # other lines select the planted root.
                first = str(other if group_label != "creds-group-cmd" else real)
                line = (
                    group_form.replace("{real}", str(real))
                    .replace("{other}", str(other))
                    .replace("{parent}", str(real.parent))
                    .replace("{name}", real.name)
                )
                creds.write_text(
                    "VPN_USERNAME=user\n"
                    "VPN_PASSWORD=secret\n"
                    "VPN_OVPN=client\n"
                    f"VPNCTL_AUTH_ROOT={first}\n"
                    + line
                )
                creds.chmod(0o600)
                stopped = run_off(state, config)
                self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
                self.assertFalse(secret.exists())
                self.assertFalse((state / "auth.location").exists())
                self.assertFalse((state / "auth.root").exists())
                self.assertNotIn("secret", stopped.stdout + stopped.stderr)
                self.assertNotIn("fixture", stopped.stdout + stopped.stderr)

        cont_forms = (
            ("creds-fd-cont", "{other} 2\\\n>/dev/null\n"),
            ("creds-tail-cont", "{other} \\\n2>/dev/null\n"),
        )
        for cont_label, cont_form in cont_forms:
            with self.subTest(label=cont_label):
                token = "f" * 32
                real = self.auth_base / (cont_label + "-real")
                other = self.auth_base / (cont_label + "-other")
                secret = plant_named(real, token)
                state = self.root / ("drop-" + cont_label)
                state.mkdir()
                state.chmod(0o700)
                (state / "auth.location").write_text(token)
                (state / "auth.location").chmod(0o600)
                (state / "auth.root").write_bytes(str(real).encode())
                (state / "auth.root").chmod(0o600)
                config = self.root / ("vpnctl-config-" + cont_label)
                config.mkdir()
                config.chmod(0o700)
                creds = config / "credentials.env"
                creds.write_text(
                    "VPN_USERNAME=user\n"
                    "VPN_PASSWORD=secret\n"
                    "VPN_OVPN=client\n"
                    f"VPNCTL_AUTH_ROOT={real}\n"
                    "VPNCTL_AUTH_ROOT="
                    + cont_form.replace("{other}", str(other))
                )
                creds.chmod(0o600)
                stopped = run_off(state, config)
                self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
                self.assertIn("refusing auth root in credentials file", stopped.stderr)
                self.assertTrue(secret.is_file())
                self.assertEqual((state / "auth.location").read_text(), token)
                self.assertEqual((state / "auth.root").read_bytes(), str(real).encode())
                self.assertFalse(self.sudo_log.exists())

        with self.subTest(label="creds-comment-separator"):
            token = "f" * 32
            real = self.auth_base / "comment-separator-real"
            secret = plant_named(real, token)
            state = self.root / "drop-comment-separator"
            state.mkdir()
            state.chmod(0o700)
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            config = self.root / "vpnctl-config-comment-separator"
            config.mkdir()
            config.chmod(0o700)
            creds = config / "credentials.env"
            # 63 command bytes, then ';' makes 64. The next '#' used to be
            # dropped, so the quote in that comment swallowed the root.
            command = ("c" * 63) + ';#"quote'
            creds.write_text(
                "VPN_USERNAME=user\n"
                "VPN_PASSWORD=secret\n"
                "VPN_OVPN=client\n"
                + command
                + "\n"
                + f"VPNCTL_AUTH_ROOT={real}\n"
            )
            creds.chmod(0o600)
            stopped = run_off(state, config)
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        comment_parens = (
            ("creds-comment-paren", '(true)#"quote'),
            ("creds-comment-paren-sep", 'true;(true)#"quote'),
        )
        for paren_label, paren_line in comment_parens:
            with self.subTest(label=paren_label):
                token = "f" * 32
                real = self.auth_base / (paren_label + "-real")
                secret = plant_named(real, token)
                state = self.root / ("drop-" + paren_label)
                state.mkdir()
                state.chmod(0o700)
                (state / "auth.location").write_text(token)
                (state / "auth.location").chmod(0o600)
                (state / "auth.root").write_bytes(str(real).encode())
                (state / "auth.root").chmod(0o600)
                config = self.root / ("vpnctl-config-" + paren_label)
                config.mkdir()
                config.chmod(0o700)
                creds = config / "credentials.env"
                creds.write_text(
                    "VPN_USERNAME=user\n"
                    "VPN_PASSWORD=secret\n"
                    "VPN_OVPN=client\n"
                    + paren_line
                    + "\n"
                    + f"VPNCTL_AUTH_ROOT={real}\n"
                )
                creds.chmod(0o600)
                stopped = run_off(state, config)
                self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
                self.assertFalse(secret.exists())
                self.assertFalse((state / "auth.location").exists())
                self.assertFalse((state / "auth.root").exists())
                self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        with self.subTest(label="creds-dollar-paren-quote"):
            token = "f" * 32
            real = self.auth_base / "dollar-paren-quote-real"
            secret = plant_named(real, token)
            state = self.root / "drop-dollar-paren-quote"
            state.mkdir()
            state.chmod(0o700)
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            (state / "auth.root").write_bytes(str(real).encode())
            (state / "auth.root").chmod(0o600)
            config = self.root / "vpnctl-config-dollar-paren-quote"
            config.mkdir()
            config.chmod(0o700)
            creds = config / "credentials.env"
            creds.write_text(
                "VPN_USERNAME=user\n"
                "VPN_PASSWORD=secret\n"
                "VPN_OVPN=client\n"
                'echo $(true)#"quote\n'
                f"VPNCTL_AUTH_ROOT={real}\n"
            )
            creds.chmod(0o600)
            stopped = run_off(state, config)
            self.assertNotEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertTrue(secret.is_file())
            self.assertEqual((state / "auth.root").read_bytes(), str(real).encode())
            self.assertEqual((state / "auth.location").read_text(), token)
            self.assertFalse(self.sudo_log.exists())

        with self.subTest(label="creds-comment-paren-nl"):
            token = "f" * 32
            real = self.auth_base / "comment-paren-nl-real"
            secret = plant_named(real, token)
            state = self.root / "drop-comment-paren-nl"
            state.mkdir()
            state.chmod(0o700)
            (state / "auth.location").write_text(token)
            (state / "auth.location").chmod(0o600)
            (state / "auth.root").write_bytes(str(real).encode())
            (state / "auth.root").chmod(0o600)
            config = self.root / "vpnctl-config-comment-paren-nl"
            config.mkdir()
            config.chmod(0o700)
            creds = config / "credentials.env"
            creds.write_text(
                "VPN_USERNAME=user\n"
                "VPN_PASSWORD=secret\n"
                "VPN_OVPN=client\n"
                "(\n"
                "true\n"
                ')#"comment\n'
                f"VPNCTL_AUTH_ROOT={real}\n"
            )
            creds.chmod(0o600)
            stopped = run_off(state, config)
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            self.assertFalse(secret.exists())
            self.assertFalse((state / "auth.location").exists())
            self.assertFalse((state / "auth.root").exists())
            self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        open_parens = (
            ("creds-comment-paren-open", '(#"comment\ntrue\n)\n'),
            ("creds-comment-paren-open-sep", 'true;(#"comment\ntrue\n)\n'),
        )
        for open_label, open_line in open_parens:
            with self.subTest(label=open_label):
                token = "f" * 32
                real = self.auth_base / (open_label + "-real")
                earlier = self.auth_base / (open_label + "-early")
                secret = plant_named(real, token)
                state = self.root / ("drop-" + open_label)
                state.mkdir()
                state.chmod(0o700)
                (state / "auth.location").write_text(token)
                (state / "auth.location").chmod(0o600)
                (state / "auth.root").write_bytes(str(real).encode())
                (state / "auth.root").chmod(0o600)
                config = self.root / ("vpnctl-config-" + open_label)
                config.mkdir()
                config.chmod(0o700)
                creds = config / "credentials.env"
                creds.write_text(
                    "VPN_USERNAME=user\n"
                    "VPN_PASSWORD=secret\n"
                    "VPN_OVPN=client\n"
                    f"VPNCTL_AUTH_ROOT={earlier}\n"
                    + open_line
                    + f"VPNCTL_AUTH_ROOT={real}\n"
                )
                creds.chmod(0o600)
                stopped = run_off(state, config)
                self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
                self.assertFalse(secret.exists())
                self.assertFalse((state / "auth.location").exists())
                self.assertFalse((state / "auth.root").exists())
                self.assertNotIn("secret", stopped.stdout + stopped.stderr)

        quoted_words = (
            ("creds-quoted-word", 'echo"start\nVPNCTL_AUTH_ROOT={wrong}\nend"'),
            ("creds-quoted-squote", "echo'start\nVPNCTL_AUTH_ROOT={wrong}\nend'"),
            ("creds-quoted-ansi", "echo$'start\nVPNCTL_AUTH_ROOT={wrong}\nend'"),
            ("creds-quoted-lead", '"start\nVPNCTL_AUTH_ROOT={wrong}\nend"'),
        )
        for qword_label, qword in quoted_words:
            with self.subTest(label=qword_label):
                token = "f" * 32
                real = self.auth_base / (qword_label + "-real")
                wrong = self.auth_base / (qword_label + "-wrong")
                real_secret = plant_named(real, token)
                wrong_secret = plant_named(wrong, token)
                state = self.root / ("drop-" + qword_label)
                state.mkdir()
                state.chmod(0o700)
                (state / "auth.location").write_text(token)
                (state / "auth.location").chmod(0o600)
                (state / "auth.root").write_bytes(str(real).encode())
                (state / "auth.root").chmod(0o600)
                config = self.root / ("vpnctl-config-" + qword_label)
                config.mkdir()
                config.chmod(0o700)
                creds = config / "credentials.env"
                creds.write_text(
                    "VPN_USERNAME=user\n"
                    "VPN_PASSWORD=secret\n"
                    "VPN_OVPN=client\n"
                    f"VPNCTL_AUTH_ROOT={real}\n"
                    + qword.replace("{wrong}", str(wrong))
                    + "\n"
                )
                creds.chmod(0o600)
                stopped = run_off(state, config)
                self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
                self.assertFalse(real_secret.exists())
                self.assertTrue(wrong_secret.is_file())
                self.assertFalse((state / "auth.location").exists())
                self.assertFalse((state / "auth.root").exists())
                self.assertNotIn("secret", stopped.stdout + stopped.stderr)

    def test_known_hosts_append_keeps_a_record_without_a_newline(self) -> None:
        other, _fingerprint = self._public_line("other.example")
        line, _fingerprint = self._public_line("gitlab.example")
        ssh_dir = self.home / ".ssh"
        ssh_dir.mkdir(mode=0o700)
        known = ssh_dir / "known_hosts"
        known.write_bytes(other.encode("utf-8"))
        supplied = self.root / "gitlab-known-host"
        supplied.write_text(line + "\n")
        supplied.chmod(0o600)

        result = self.run_trust(
            GITLAB_HOST="gitlab.example",
            GITLAB_KNOWN_HOST_FILE=str(supplied),
        )

        text = known.read_text()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(text, other + "\n" + line + "\n")
        self.assertNotIn(other + "gitlab.example", text)
        self.assertEqual(stat.S_IMODE(known.stat().st_mode), 0o600)

    def test_known_hosts_write_failure_keeps_existing_records(self) -> None:
        other, _fingerprint = self._public_line("other.example")
        line, _fingerprint = self._public_line("gitlab.example")
        ssh_dir = self.home / ".ssh"
        ssh_dir.mkdir(mode=0o700)
        known = ssh_dir / "known_hosts"
        original = (other + "\n").encode("utf-8")
        known.write_bytes(original)
        known.chmod(0o644)
        supplied = self.root / "gitlab-known-host"
        supplied.write_text(line + "\n")
        supplied.chmod(0o600)
        link = self.bin / "python3"
        link.unlink()
        _write_exec(
            link,
            "#!/bin/sh\n"
            "stdin=$(cat)\n"
            "case \"$stdin\" in\n"
            "  *'os.O_CREAT | os.O_APPEND'*)\n"
            "    if [ \"${FAIL_HOSTS_APPEND:-}\" = 1 ]; then\n"
            "      exit 37\n"
            "    fi\n"
            "    ;;\n"
            "esac\n"
            f"printf '%s' \"$stdin\" | exec {self.python} \"$@\"\n",
        )

        result = self.run_trust(
            GITLAB_HOST="gitlab.example",
            GITLAB_KNOWN_HOST_FILE=str(supplied),
            FAIL_HOSTS_APPEND="1",
        )

        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(known.read_bytes(), original)
        self.assertNotIn(line, known.read_text())
        self.assertEqual(stat.S_IMODE(known.stat().st_mode), 0o644)

    def test_known_hosts_append_separates_a_partial_concurrent_record(self) -> None:
        text = INNER.read_text()
        marker = "python3 - \"$kh\" \"$supplied\" <<'PY'\n"
        start = text.index(marker) + len(marker)
        script = text[start:text.index("\nPY\n", start)]
        line, _fingerprint = self._public_line("gitlab.example")
        partial, _fingerprint = self._public_line("partial.example")
        partial_b = partial.encode("utf-8")
        line_b = line.encode("utf-8")
        ssh_dir = self.home / ".ssh"
        ssh_dir.mkdir(mode=0o700)
        known = ssh_dir / "known_hosts"
        real_open = os.open
        real_write = os.write

        def lookup(host: str) -> int:
            result = subprocess.run(
                ["/usr/bin/ssh-keygen", "-F", host, "-f", str(known)],
                capture_output=True,
                text=True,
                check=False,
            )
            return result.returncode

        known.write_bytes(b"old.example ssh-ed25519 AAAOLD\n")
        state = {"done": False}

        def write(fd: int, data: bytes) -> int:
            if not state["done"]:
                state["done"] = True
                extra = real_open(str(known), os.O_WRONLY | os.O_APPEND)
                try:
                    if real_write(extra, partial_b) != len(partial_b):
                        raise OSError("short concurrent write")
                finally:
                    os.close(extra)
            return real_write(fd, data)

        with unittest.mock.patch("os.write", write), unittest.mock.patch.object(
            sys, "argv", ["append", str(known), line]
        ):
            exec(compile(script, "append_known_host", "exec"), {"__name__": "append"})
        data = known.read_bytes()
        self.assertNotIn(partial_b + line_b, data)
        self.assertIn(b"\n" + partial_b + b"\n" + line_b + b"\n", data)
        self.assertEqual(lookup("gitlab.example"), 0)
        self.assertEqual(lookup("partial.example"), 0)

        known.unlink()
        with unittest.mock.patch.object(sys, "argv", ["append", str(known), line]):
            exec(compile(script, "append_known_host", "exec"), {"__name__": "append"})
        self.assertEqual(known.read_bytes(), b"\n" + line_b + b"\n")
        self.assertEqual(stat.S_IMODE(known.stat().st_mode), 0o600)
        self.assertEqual(lookup("gitlab.example"), 0)

    def test_auth_directive_keeps_non_utf8_path_bytes(self) -> None:
        text = INNER.read_text()
        marker = "python3 - \"$VPN_CONFIG_FILE\" \"$VPN_AUTH_FILE\" <<'PY'\n"
        start = text.index(marker) + len(marker)
        script = text[start:text.index("\nPY\n", start)]
        auth = "/var/state/" + "\udcff" + "/auth.txt"
        auth_b = os.fsencode(auth)
        quoted = b"auth-user-pass '" + auth_b + b"'\n"
        config = self.root / "client.ovpn"
        cases = {
            "bare": b"client\nauth-user-pass\n",
            "missing": b"client\n",
            "bare-no-newline": b"client\nauth-user-pass",
            "hash-comment": b"client\nauth-user-pass # comment\n",
            "semicolon-comment": b"client\nauth-user-pass ; note\n",
            "dashed-bare": b"client\n--auth-user-pass\n",
            "dashed-comment": b"client\n--auth-user-pass # comment\n",
        }
        for label, body in cases.items():
            with self.subTest(label=label):
                config.write_bytes(body)
                with unittest.mock.patch.object(sys, "argv", ["attach", str(config), auth]):
                    exec(compile(script, "attach_auth_user_pass", "exec"), {"__name__": "attach"})
                data = config.read_bytes()
                self.assertIn(quoted, data)
                self.assertEqual(data.count(b"auth-user-pass "), 1)
                self.assertNotIn(b"--auth-user-pass", data)
                self.assertNotIn(b"auth-user-pass " + auth_b + b"\n", data)

        spaced = "/var/state/" + "\udcff" + " dir/auth.txt"
        spaced_b = os.fsencode(spaced)
        config.write_bytes(b"client\n")
        with unittest.mock.patch.object(sys, "argv", ["attach", str(config), spaced]):
            exec(compile(script, "attach_auth_user_pass", "exec"), {"__name__": "attach"})
        self.assertIn(b"auth-user-pass '" + spaced_b + b"'\n", config.read_bytes())

        quoted_path = "/var/o'brien/my auth"
        config.write_bytes(b"client\n")
        with unittest.mock.patch.object(sys, "argv", ["attach", str(config), quoted_path]):
            exec(compile(script, "attach_auth_user_pass", "exec"), {"__name__": "attach"})
        self.assertIn(b'auth-user-pass "/var/o\'brien/my\\ auth"\n', config.read_bytes())

        config.write_bytes(b"client\nauth-user-pass /other/auth.txt # comment\n")
        with unittest.mock.patch.object(sys, "argv", ["attach", str(config), auth]):
            exec(compile(script, "attach_auth_user_pass", "exec"), {"__name__": "attach"})
        data = config.read_bytes()
        self.assertIn(b"auth-user-pass /other/auth.txt # comment\n", data)
        self.assertNotIn(auth_b, data)
        self.assertEqual(data.count(b"auth-user-pass"), 1)

        config.write_bytes(b"client\n--auth-user-pass /other/auth.txt\n")
        with unittest.mock.patch.object(sys, "argv", ["attach", str(config), auth]):
            exec(compile(script, "attach_auth_user_pass", "exec"), {"__name__": "attach"})
        data = config.read_bytes()
        self.assertEqual(data, b"client\n--auth-user-pass /other/auth.txt\n")
        self.assertNotIn(auth_b, data)
        self.assertEqual(data.count(b"auth-user-pass"), 1)

        kept = {
            "bom": b"\xef\xbb\xbf--auth-user-pass /original/auth.txt\n",
            "form-feed": b"--auth-user-pass\f/original/auth.txt\n",
            "vertical-tab": b"--auth-user-pass\v/original/auth.txt\n",
            "carriage-return": b"--auth-user-pass\r/original/auth.txt\n",
            "carriage-return-plain": b"auth-user-pass\r/original/auth.txt\n",
        }
        for label, body in kept.items():
            with self.subTest(label=label):
                config.write_bytes(body)
                with unittest.mock.patch.object(sys, "argv", ["attach", str(config), auth]):
                    exec(compile(script, "attach_auth_user_pass", "exec"), {"__name__": "attach"})
                data = config.read_bytes()
                self.assertEqual(data, body)
                self.assertNotIn(auth_b, data)
                self.assertEqual(data.count(b"auth-user-pass"), 1)

        blocks = {
            "inline": b"<auth-user-pass>\nauth-user-pass\nsecret\n</auth-user-pass>\n",
            "inline-bom": b"\xef\xbb\xbf<auth-user-pass>\nuser\nsecret\n</auth-user-pass>\n",
            "inline-dashed": b"--<auth-user-pass>\nuser\nsecret\n  </auth-user-pass>\n",
            "inline-cr": b"<auth-user-pass>\r\nuser\nsecret\n</auth-user-pass>\r\n",
        }
        for label, body in blocks.items():
            with self.subTest(label=label):
                config.write_bytes(body)
                with unittest.mock.patch.object(sys, "argv", ["attach", str(config), auth]):
                    exec(compile(script, "attach_auth_user_pass", "exec"), {"__name__": "attach"})
                data = config.read_bytes()
                self.assertEqual(data, body)
                self.assertNotIn(auth_b, data)

        config.write_bytes(b"client\r\nauth-user-pass\r\n")
        with unittest.mock.patch.object(sys, "argv", ["attach", str(config), auth]):
            exec(compile(script, "attach_auth_user_pass", "exec"), {"__name__": "attach"})
        self.assertEqual(config.read_bytes(), b"client\r\n" + quoted)

        foreign = {
            "proxy-password": (
                b"<http-proxy-user-pass>\nproxy-user\n<auth-user-pass>\n"
                b"</http-proxy-user-pass>\nauth-user-pass\n"
            ),
            "proxy-only": (
                b"<http-proxy-user-pass>\nproxy-user\n<auth-user-pass>\n"
                b"</http-proxy-user-pass>\n"
            ),
            "ca-line": b"<ca>\nauth-user-pass /not-a-directive\n</ca>\nauth-user-pass\n",
        }
        for label, body in foreign.items():
            with self.subTest(label=label):
                config.write_bytes(body)
                with unittest.mock.patch.object(sys, "argv", ["attach", str(config), auth]):
                    exec(compile(script, "attach_auth_user_pass", "exec"), {"__name__": "attach"})
                data = config.read_bytes()
                if body.endswith(b"auth-user-pass\n"):
                    expect = body[: -len(b"auth-user-pass\n")] + quoted
                else:
                    expect = body + quoted
                self.assertEqual(data, expect)

    def test_identity_matches_non_utf8_state_paths(self) -> None:
        text = INNER.read_text()
        start = text.index("sudo -n python3 -c '") + len("sudo -n python3 -c '")
        script = text[start:text.index("\n' \"$pid\"", start)]
        config = "/var/state/" + "\udcff" + "/client.ovpn"
        pidfile = "/var/state/" + "\udcff" + "/openvpn.pid"
        ascii_config = "/var/state/client.ovpn"
        ascii_pid = "/var/state/openvpn.pid"

        def cmdline(config_path: str, pid_path: str, gap: bytes = b"") -> bytes:
            fields = [
                b"/usr/sbin/openvpn",
                b"--config",
                gap,
                os.fsencode(config_path),
                b"--daemon",
                b"vpnctl",
                b"--writepid",
                os.fsencode(pid_path),
            ]
            if gap == b"":
                fields = [field for field in fields if field != b""]
            return b"\0".join(fields) + b"\0"

        def run(raw: bytes, config_path: str, pid_path: str, comm: bytes = b"openvpn\n") -> int:
            import io

            def fake_open(path: str, mode: str = "r", *args: object, **kwargs: object) -> io.BytesIO:
                if path.endswith("/comm"):
                    return io.BytesIO(comm)
                if path.endswith("/cmdline"):
                    return io.BytesIO(raw)
                raise OSError(path)

            with unittest.mock.patch("os.readlink", return_value="/usr/sbin/openvpn"), unittest.mock.patch(
                "builtins.open", fake_open
            ), unittest.mock.patch.object(sys_argv_module(), "argv", ["-c", "4242", config_path, pid_path]):
                try:
                    exec(compile(script, "pid_is_our_openvpn", "exec"), {"__name__": "checker"})
                except SystemExit as exc:
                    return int(exc.code or 0)
            return 0

        def sys_argv_module():
            import sys
            return sys

        self.assertEqual(run(cmdline(ascii_config, ascii_pid), ascii_config, ascii_pid), 0)
        self.assertEqual(run(cmdline(config, pidfile), config, pidfile), 0)
        self.assertNotEqual(run(cmdline(config, pidfile, gap=b""), ascii_config, ascii_pid), 0)
        self.assertNotEqual(
            run(cmdline(config, pidfile), config, pidfile, comm=b"open vpn\n"),
            0,
        )
        gapped = b"\0".join([
            b"/usr/sbin/openvpn",
            b"--config",
            b"",
            os.fsencode(config),
            b"--daemon",
            b"vpnctl",
            b"--writepid",
            os.fsencode(pidfile),
        ]) + b"\0"
        self.assertNotEqual(run(gapped, config, pidfile), 0)

    def test_wrapper_on_installs_trust_without_vpn_secrets(self) -> None:
        line, fingerprint = self._public_line()
        supplied = self.root / "gitlab-known-host"
        supplied.write_text(line + "\n")
        supplied.chmod(0o600)
        up = {
            "GITLAB_HOST": "gitlab.example",
            "VPNCTL_IFACE": "tun0",
            "IP_STUB_ADDR": "10.8.0.2/32",
            "SSH_STUB_MSG": "git@gitlab.example: Permission denied (publickey).\n",
            "SSH_STUB_RC": "255",
        }

        from_file = self.run_wrapper("on", GITLAB_KNOWN_HOST_FILE=str(supplied), **up)

        known = self.home / ".ssh/known_hosts"
        self.assertEqual(from_file.returncode, 0, from_file.stdout + from_file.stderr)
        self.assertIn("Already connected", from_file.stdout)
        self.assertIn("VERIFY OK", from_file.stdout)
        self.assertNotIn("missing VPN secrets", from_file.stderr)
        self.assertEqual(known.read_text(), "\n" + line + "\n")
        self.assertFalse(self.keyscan_log.exists(), from_file.stderr)
        known.unlink()

        scanned = "gitlab.example,10.9.9.9 " + " ".join(line.split()[1:])
        from_pin = self.run_wrapper(
            "on",
            GITLAB_HOST_FINGERPRINT=fingerprint,
            KEYSCAN_LINE=scanned,
            **up,
        )
        self.assertEqual(from_pin.returncode, 0, from_pin.stdout + from_pin.stderr)
        self.assertIn("Already connected", from_pin.stdout)
        self.assertNotIn("missing VPN secrets", from_pin.stderr)
        self.assertEqual(known.read_text(), "\n" + line + "\n")
        self.assertNotIn("10.9.9.9", known.read_text())
        self.assertTrue(self.keyscan_log.exists(), from_pin.stderr)

    def test_wrapper_on_missing_trust_does_not_require_vpn_secrets(self) -> None:
        state = self.root / "up-state"
        state.mkdir()
        state.chmod(0o700)
        planted = state / "client.ovpn"
        planted.write_text("client\n")

        result = self.run_wrapper(
            "on",
            VPNCTL_STATE_DIR=str(state),
            GITLAB_HOST="gitlab.example",
            VPNCTL_IFACE="tun0",
            IP_STUB_ADDR="10.8.0.2/32",
        )

        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Already connected", result.stdout)
        self.assertIn("no SSH trust", result.stderr)
        self.assertNotIn("missing VPN secrets", result.stderr)
        self.assertEqual(planted.read_text(), "client\n")
        self.assertFalse((self.home / ".ssh/known_hosts").exists())

    def test_verify_classifies_ssh_failures(self) -> None:
        cases = (
            ("ssh: connect to host gitlab.example port 22: Permission denied\n", "255", 1, "FAIL transport", False),
            ("git@gitlab.example: Permission denied (publickey).\n", "255", 0, "auth-rejected", True),
            ("Welcome to GitLab, @fixture!\n", "1", 0, "authenticated", True),
            ("", "0", 0, "authenticated", True),
            ("Host key verification failed.\n", "255", 1, "FAIL host-key", False),
            ("Connection timed out\n", "255", 1, "FAIL transport", False),
            ("Unable to negotiate with 10.0.0.1 port 22: no matching host key type found.\n", "255", 1, "FAIL negotiation", False),
            ("unexpected banner\n", "1", 1, "FAIL unrecognized", False),
        )
        for message, rc, status, needle, ok in cases:
            with self.subTest(needle=needle):
                self.ssh_log.unlink(missing_ok=True)
                result = self.run_inner(
                    "verify",
                    GITLAB_HOST="gitlab.example",
                    VPNCTL_IFACE="tun0",
                    IP_STUB_ADDR="10.8.0.2/32",
                    SSH_STUB_MSG=message,
                    SSH_STUB_RC=rc,
                )
                self.assertEqual(result.returncode, status, result.stdout + result.stderr)
                self.assertIn(needle, result.stdout)
                if ok:
                    self.assertIn("VERIFY OK", result.stdout)
                else:
                    self.assertNotIn("VERIFY OK", result.stdout)
                logged = self.ssh_log.read_text()
                self.assertIn("UpdateHostKeys=no", logged)
                self.assertIn("StrictHostKeyChecking=yes", logged)

    def test_verify_stops_when_tcp_fails(self) -> None:
        result = self.run_inner(
            "verify",
            GITLAB_HOST="gitlab.example",
            VPNCTL_IFACE="tun0",
            IP_STUB_ADDR="10.8.0.2/32",
            NC_STUB_RC="1",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("gitlab ssh/22: FAIL", result.stdout)
        self.assertNotIn("VERIFY OK", result.stdout)
        self.assertFalse(self.ssh_log.exists())

    def test_empty_gitlab_host_skips_the_probe(self) -> None:
        result = self.run_inner(
            "verify",
            GITLAB_HOST="",
            VPNCTL_IFACE="tun0",
            IP_STUB_ADDR="10.8.0.2/32",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("gitlab probe: skipped", result.stdout)
        self.assertIn("VERIFY OK", result.stdout)
        self.assertFalse(self.ssh_log.exists())

    def test_image_does_not_bake_the_host_key_file(self) -> None:
        provisioner = (REPOSITORY / "vm-images/common/scripts/system_add_vpnctl.sh").read_text()
        self.assertIn("/home/ubuntu/.config/vpnctl/gitlab-known-host", provisioner)
        for name in ("ubuntu26", "ubuntu26-arm64"):
            text = (REPOSITORY / f"vm-images/aws/agentic/build/{name}/tests/goss.yaml").read_text()
            self.assertIn("/home/ubuntu/.config/vpnctl/gitlab-known-host:", text)
            self.assertIn("exists: false", text.split("/home/ubuntu/.config/vpnctl/gitlab-known-host:", 1)[1][:80])


if __name__ == "__main__":
    unittest.main()
