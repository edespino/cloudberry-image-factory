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
        self.root = Path(self.temporary.name)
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
        self.assertEqual(inner.count('rm -f "$VPN_AUTH_FILE"'), 2)
        self.assertNotIn("tr -d '\\r'", inner)
        self.assertNotIn('data.replace(b"\\r", b"")', inner)
        self.assertNotIn('chmod 600 "$kh" || die', inner)
        self.assertIn('chmod 600 "$kh" || return 1', inner)
        self.assertNotIn("os.O_TRUNC", inner)
        self.assertNotIn('open(path, "r+b")', inner)
        self.assertNotIn('open(path, "wb")', inner)
        self.assertNotIn(': >"$kh"', inner)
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

        result = self.run_inner("off", VPNCTL_STATE_DIR=str(state))

        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("not signaling", result.stderr)
        self.assert_no_kill()
        self.assertIsNone(sleeper.poll())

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
        self.assertIn("kill", self.sudo_log.read_text().split())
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
