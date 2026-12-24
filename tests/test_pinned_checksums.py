"""Stored checksum preflight: scope, architecture, and failure output."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
from pathlib import Path
import re
import sys
import tempfile
import time
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]
CHECKER = REPOSITORY / "vm-images/scripts/check-pinned-checksums.py"

_SPEC = importlib.util.spec_from_file_location("check_pinned_checksums", CHECKER)
assert _SPEC is not None and _SPEC.loader is not None
CHECK = importlib.util.module_from_spec(_SPEC)
sys.modules["check_pinned_checksums"] = CHECK
# The loader would write vm-images/scripts/__pycache__, and the template
# scan reads every entry in that directory.
_WRITE_BYTECODE = sys.dont_write_bytecode
sys.dont_write_bytecode = True
_SPEC.loader.exec_module(CHECK)
sys.dont_write_bytecode = _WRITE_BYTECODE

HEX64_A = "a" * 64
HEX64_B = "b" * 64
HEX64_C = "c" * 64

GO_AMD64 = "174b28eaedab04ef98bf14ee72d24122d14f66fcde618c76028b61d9f88fff91"
GO_ARM64 = "6646f0fca41f88090aef3ebbfc2b93a80b33c329f16f8a140302809eea0ebbdb"
VIMRC_SHA = "86e6aa922456180f9e154aa49813ac0b5c749f33041e895a2a0f1d3c9ef93a49"
TMUX_SHA = "b3a524263897f9a023f50f4c4de86c47539ca424581b998e9ec7d355c0f463fd"
VIMRC_URL = (
    "https://gist.githubusercontent.com/simonista/8703722/raw/"
    "d08f2b4dc10452b97d3ca15386e9eed457a53c61/.vimrc"
)
TMUX_URL = "https://raw.githubusercontent.com/tony/tmux-config/master/.tmux.conf"
MAVEN_SHA = (
    "7d3df2acfb4fd2a6e0e2bd19509e336484cc7c205e6c26bdba4cf5656a6513ee"
    "64d97e8de0350eb484b8e905c9b4b0058b9a14086293fed788599b593a3c16ff"
)
MAVEN_URL = (
    "https://archive.apache.org/dist/maven/maven-3/3.10.3/binaries/"
    "apache-maven-3.10.3-bin.tar.gz"
)
RUST_VERSION = "1.101.0"
RUSTC_AMD64 = "e4b015cbd2cc8abd44ab79e97f813e9f6053069ef1cb3093829d2f25e1a6baed"
RUSTC_ARM64 = "accc191a7172350b5e14938f3469e56eabd61be07633546dbd7d8191d226a16a"
CARGO_AMD64 = "3e345d27736d3fd84da125f6d9023c493bceaa3a8a6d5007cb3988a28fbca20e"
RUST_STD_AMD64 = "6114df92459b012144a6cdefd7779549344a115cb145d55541a51cba7719b3b4"
RUSTFMT_AMD64 = "e7e9e6336f64abfb6931ebf86fe53f0f5a335d9f839b7e0f8e0a50ad2ea98e05"
CLIPPY_AMD64 = "f5c4516c2e69d95a10ee2103d723470654b9b8ab17c499827736df52299ea40f"
REVIEW_PINS = {
    "VIMRC_SHA256",
    "TMUX_SHA256",
    "GO_SHA256",
    "MAVEN_SHA512",
    "RUSTC_SHA256",
    "CARGO_SHA256",
    "RUST_STD_SHA256",
    "RUSTFMT_SHA256",
    "CLIPPY_SHA256",
}

GO_SCRIPT = """GO_VERSION="go1.2.3"
case "$(uname -m)" in
  x86_64)
    GO_ARCH="amd64"
    GO_SHA256="%s"
    ;;
  aarch64|arm64)
    GO_ARCH="arm64"
    GO_SHA256="%s"
    ;;
  *)
    echo "ERROR: Unsupported architecture: $(uname -m)"; exit 1
    ;;
esac
GO_TARBALL="${GO_VERSION}.linux-${GO_ARCH}.tar.gz"
GO_URL="https://go.dev/dl/${GO_TARBALL}"
""" % (HEX64_A, HEX64_B)

ESCAPED_CASE = r"""case "\$(uname -m)" in
  x86_64) PIN_SHA256="%s" ;;
  aarch64|arm64) PIN_SHA256="%s" ;;
esac
PIN_URL="https://example.com/pin"
""" % (HEX64_A, HEX64_B)


class PinnedChecksumTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def _hcl(self, os_name: str, hcl: str, scripts: dict[str, str]) -> Path:
        target = self.root / "vm-images/aws/agentic/build" / os_name
        target.mkdir(parents=True)
        path = target / "main.pkr.hcl"
        path.write_text(hcl)
        for name, text in scripts.items():
            script = target / name
            script.parent.mkdir(parents=True, exist_ok=True)
            script.write_text(text)
        return path

    def _run(self, hcl: Path, fetch) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = CHECK.check(hcl, fetch)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_mismatch_reports_the_pin_and_match_is_quiet(self) -> None:
        hcl = self._hcl(
            "ubuntu26",
            'provisioner "shell" {\n  script = "scripts/pin.sh"\n}\n',
            {
                "scripts/pin.sh": (
                    f'PIN_SHA256="{HEX64_A}"\n'
                    'PIN_URL="https://example.com/pin.bin"\n'
                )
            },
        )
        seen: list[str] = []

        def fetch(url: str, algo: str) -> str:
            seen.append(url)
            self.assertEqual(algo, "sha256")
            return HEX64_C

        code, stdout, _stderr = self._run(hcl, fetch)
        self.assertEqual(code, 1)
        self.assertEqual(seen, ["https://example.com/pin.bin"])
        self.assertIn("pinned checksum mismatch: PIN_SHA256", stdout)
        self.assertIn("script: vm-images/aws/agentic/build/ubuntu26/scripts/pin.sh", stdout)
        self.assertIn("url: https://example.com/pin.bin", stdout)
        self.assertIn(f"expected: {HEX64_A}", stdout)
        self.assertIn(f"computed: {HEX64_C}", stdout)

        code, stdout, _stderr = self._run(hcl, lambda _url, _algo: HEX64_A)
        self.assertEqual(code, 0)
        self.assertIn("pinned checksum ok:", stdout)
        self.assertNotIn("mismatch", stdout)

    def test_comment_and_unreferenced_script_are_not_fetched(self) -> None:
        hcl = self._hcl(
            "ubuntu26",
            "\n".join(
                [
                    "# script = \"scripts/ignored.sh\"",
                    "provisioner \"shell\" {",
                    "  # script = \"scripts/ignored.sh\"",
                    "  script = \"scripts/used.sh\"",
                    "}",
                    "# provisioner \"shell\" { script = \"scripts/ignored.sh\" }",
                ]
            )
            + "\n",
            {
                "scripts/used.sh": (
                    f'USED_SHA256="{HEX64_A}"\n'
                    'USED_URL="https://example.com/used"\n'
                ),
                "scripts/ignored.sh": (
                    f'IGNORED_SHA256="{HEX64_B}"\n'
                    'IGNORED_URL="https://example.com/ignored"\n'
                ),
                "scripts/extra.sh": (
                    f'EXTRA_SHA256="{HEX64_C}"\n'
                    'EXTRA_URL="https://example.com/extra"\n'
                ),
            },
        )
        seen: list[str] = []

        def fetch(url: str, _algo: str) -> str:
            seen.append(url)
            return HEX64_A

        code, _stdout, stderr = self._run(hcl, fetch)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(seen, ["https://example.com/used"])

    def test_architecture_keeps_one_arm(self) -> None:
        script = {"scripts/go.sh": GO_SCRIPT}
        x86 = self._hcl(
            "ubuntu26",
            "\n".join(
                [
                    'architecture = "x86_64"',
                    'provisioner "shell" {',
                    '  script = "scripts/go.sh"',
                    "}",
                ]
            )
            + "\n",
            script,
        )
        arm = self._hcl(
            "ubuntu26-arm64",
            'provisioner "shell" {\n  script = "scripts/go.sh"\n}\n',
            script,
        )
        x86_pins = CHECK.collect_pins(x86)
        arm_pins = CHECK.collect_pins(arm)
        self.assertEqual(
            [(pin.label, pin.expected, pin.url) for pin in x86_pins],
            [("GO_SHA256", HEX64_A, "https://go.dev/dl/go1.2.3.linux-amd64.tar.gz")],
        )
        self.assertEqual(
            [(pin.label, pin.expected, pin.url) for pin in arm_pins],
            [("GO_SHA256", HEX64_B, "https://go.dev/dl/go1.2.3.linux-arm64.tar.gz")],
        )

    def test_escaped_uname_case_keeps_one_arm(self) -> None:
        hcl = self._hcl(
            "ubuntu26",
            'architecture = "x86_64"\n'
            'provisioner "shell" {\n  script = "scripts/pin.sh"\n}\n',
            {"scripts/pin.sh": ESCAPED_CASE},
        )
        pins = CHECK.collect_pins(hcl)
        self.assertEqual([pin.expected for pin in pins], [HEX64_A])

    def test_shell_comment_pin_is_ignored(self) -> None:
        hcl = self._hcl(
            "ubuntu26",
            'provisioner "shell" {\n  script = "scripts/pin.sh"\n}\n',
            {
                "scripts/pin.sh": (
                    f'# OLD_SHA256="{HEX64_B}"\n'
                    f'# OLD_URL="https://example.com/old"\n'
                    f'PIN_SHA256="{HEX64_A}"\n'
                    'PIN_URL="https://example.com/pin"\n'
                )
            },
        )
        pins = CHECK.collect_pins(hcl)
        self.assertEqual([pin.label for pin in pins], ["PIN_SHA256"])
        self.assertEqual(pins[0].url, "https://example.com/pin")

    def test_unquoted_and_trailing_comment_pins_are_checked(self) -> None:
        forms = (
            f'PIN_SHA256={HEX64_A}\nPIN_URL=https://example.com/pin\n',
            f'PIN_SHA256="{HEX64_A}" # pinned file\n'
            'PIN_URL="https://example.com/pin" # source\n',
            f"PIN_SHA256='{HEX64_A}' # pinned file\n"
            "PIN_URL='https://example.com/pin'\n",
        )
        for index, script in enumerate(forms):
            hcl = self._hcl(
                f"form{index}",
                'provisioner "shell" {\n  script = "scripts/pin.sh"\n}\n',
                {"scripts/pin.sh": script},
            )
            seen: list[str] = []

            def fetch(url: str, _algo: str, seen: list[str] = seen) -> str:
                seen.append(url)
                return HEX64_B

            code, stdout, _stderr = self._run(hcl, fetch)
            self.assertEqual(seen, ["https://example.com/pin"])
            self.assertEqual(code, 1)
            self.assertIn("pinned checksum mismatch: PIN_SHA256", stdout)

    def test_malformed_literal_pin_fails_before_fetch(self) -> None:
        forms = (
            f'PIN_SHA256="{HEX64_A[:-1]}g"\nPIN_URL="https://example.com/pin"\n',
            f'PIN_SHA256={HEX64_A[:-1]}g # typo\nPIN_URL="https://example.com/pin"\n',
            f'PIN_SHA256="{HEX64_A.upper()}"\nPIN_URL="https://example.com/pin"\n',
            'PIN_SHA256=""\nPIN_URL="https://example.com/pin"\n',
            f'PIN_SHA256="{HEX64_A}"#pinned\nPIN_URL="https://example.com/pin"\n',
            "PIN_SHA256='${digest}'\nPIN_URL='https://example.com/pin'\n",
            f"PIN_SHA256='{HEX64_A}'#pinned\nPIN_URL='https://example.com/pin'\n",
        )
        for index, script in enumerate(forms):
            hcl = self._hcl(
                f"bad{index}",
                'provisioner "shell" {\n  script = "scripts/pin.sh"\n}\n',
                {"scripts/pin.sh": script},
            )
            called = False

            def fetch(url: str, _algo: str) -> str:
                nonlocal called
                called = True
                return HEX64_A

            code, _stdout, stderr = self._run(hcl, fetch)
            self.assertFalse(called)
            self.assertEqual(code, 1)
            self.assertIn("PIN_SHA256 is not 64 lowercase hex characters", stderr)

    def test_command_substitution_is_not_a_stored_pin(self) -> None:
        hcl = self._hcl(
            "ubuntu26",
            'provisioner "shell" {\n  script = "scripts/pin.sh"\n}\n',
            {
                "scripts/pin.sh": (
                    'PIN_SHA256="$(compute_digest pin.bin)"\n'
                    'PIN_URL="https://example.com/pin"\n'
                )
            },
        )
        called = False

        def fetch(url: str, _algo: str) -> str:
            nonlocal called
            called = True
            return HEX64_A

        code, stdout, _stderr = self._run(hcl, fetch)
        self.assertFalse(called)
        self.assertEqual(code, 0)
        self.assertIn("pinned checksums: none", stdout)

    def test_double_quoted_expansion_is_not_a_stored_pin(self) -> None:
        hcl = self._hcl(
            "ubuntu26",
            'provisioner "shell" {\n  script = "scripts/pin.sh"\n}\n',
            {
                "scripts/pin.sh": (
                    'PIN_SHA256="${digest}"\n'
                    'PIN_URL="https://example.com/pin"\n'
                )
            },
        )
        called = False

        def fetch(url: str, _algo: str) -> str:
            nonlocal called
            called = True
            return HEX64_A

        code, stdout, _stderr = self._run(hcl, fetch)
        self.assertFalse(called)
        self.assertEqual(code, 0)
        self.assertIn("pinned checksums: none", stdout)

    def test_missing_or_ambiguous_url_fails_closed(self) -> None:
        missing = self._hcl(
            "ubuntu26",
            'provisioner "shell" {\n  script = "scripts/pin.sh"\n}\n',
            {"scripts/pin.sh": f'PIN_SHA256="{HEX64_A}"\n'},
        )
        ambiguous = self._hcl(
            "demo",
            'provisioner "shell" {\n  script = "scripts/pin.sh"\n}\n',
            {
                "scripts/pin.sh": "\n".join(
                    [
                        'ITEM_VERSION="1"',
                        f'ITEM_SHA256="{HEX64_A}"',
                        'echo "https://example.com/a/${ITEM_VERSION}"',
                        'echo "https://example.com/b/${ITEM_VERSION}"',
                    ]
                )
                + "\n"
            },
        )
        with self.assertRaises(CHECK.PinError):
            CHECK.collect_pins(missing)
        with self.assertRaises(CHECK.PinError):
            CHECK.collect_pins(ambiguous)

    def test_script_outside_the_repo_is_rejected(self) -> None:
        hcl = self._hcl(
            "ubuntu26",
            'provisioner "shell" {\n'
            '  script = "../../../../../../outside.sh"\n'
            "}\n",
            {},
        )
        outside = self.root.parent / "outside.sh"
        outside.write_text(f'PIN_SHA256="{HEX64_A}"\nPIN_URL="https://example.com/x"\n')
        self.addCleanup(outside.unlink)
        with self.assertRaises(CHECK.PinError):
            CHECK.collect_pins(hcl)

    def test_duplicate_provisioner_is_one_pin(self) -> None:
        hcl = self._hcl(
            "ubuntu26",
            'provisioner "shell" {\n  script = "scripts/pin.sh"\n}\n'
            'provisioner "shell" {\n  script = "scripts/pin.sh"\n}\n',
            {
                "scripts/pin.sh": (
                    f'PIN_SHA256="{HEX64_A}"\n'
                    'PIN_URL="https://example.com/pin"\n'
                )
            },
        )
        self.assertEqual(len(CHECK.collect_pins(hcl)), 1)

    def test_refused_port_fails_fast(self) -> None:
        started = time.monotonic()
        with self.assertRaises(CHECK.FetchError):
            CHECK.fetch_url("https://127.0.0.1:1/pin.bin", "sha256")
        self.assertLess(time.monotonic() - started, 5)

    def test_ubuntu26_resolves_only_its_pins(self) -> None:
        pins = CHECK.collect_pins(
            REPOSITORY / "vm-images/aws/agentic/build/ubuntu26/main.pkr.hcl"
        )
        golang = (
            REPOSITORY / "vm-images/common/scripts/system_add_golang.sh"
        ).read_text()
        version = re.search(r'GO_VERSION="(go[0-9.]+)"', golang)
        self.assertIsNotNone(version)
        assert version is not None
        by_label = {pin.label: pin for pin in pins}
        self.assertEqual(set(by_label), REVIEW_PINS)
        self.assertEqual(by_label["VIMRC_SHA256"].expected, VIMRC_SHA)
        self.assertEqual(by_label["VIMRC_SHA256"].url, VIMRC_URL)
        self.assertEqual(by_label["TMUX_SHA256"].expected, TMUX_SHA)
        self.assertEqual(by_label["TMUX_SHA256"].url, TMUX_URL)
        self.assertEqual(by_label["GO_SHA256"].expected, GO_AMD64)
        self.assertEqual(
            by_label["GO_SHA256"].url,
            f"https://go.dev/dl/{version.group(1)}.linux-amd64.tar.gz",
        )
        self.assertNotIn(GO_ARM64, {pin.expected for pin in pins})
        self.assertEqual(by_label["MAVEN_SHA512"].expected, MAVEN_SHA)
        self.assertEqual(by_label["MAVEN_SHA512"].url, MAVEN_URL)
        self.assertEqual(by_label["RUSTC_SHA256"].expected, RUSTC_AMD64)
        self.assertEqual(
            by_label["RUSTC_SHA256"].url,
            "https://static.rust-lang.org/dist/"
            f"rustc-{RUST_VERSION}-x86_64-unknown-linux-gnu.tar.xz",
        )
        self.assertEqual(by_label["CARGO_SHA256"].expected, CARGO_AMD64)
        self.assertEqual(by_label["RUST_STD_SHA256"].expected, RUST_STD_AMD64)
        self.assertEqual(by_label["RUSTFMT_SHA256"].expected, RUSTFMT_AMD64)
        self.assertEqual(by_label["CLIPPY_SHA256"].expected, CLIPPY_AMD64)
        self.assertNotIn(RUSTC_ARM64, {pin.expected for pin in pins})
        self.assertTrue(
            by_label["TMUX_SHA256"].script.endswith(
                "vm-images/common/scripts/dbadmin_configure_environment.sh"
            )
        )

    def test_ubuntu26_arm64_uses_the_arm_go_pin(self) -> None:
        pins = CHECK.collect_pins(
            REPOSITORY / "vm-images/aws/agentic/build/ubuntu26-arm64/main.pkr.hcl"
        )
        golang = (
            REPOSITORY / "vm-images/common/scripts/system_add_golang.sh"
        ).read_text()
        version = re.search(r'GO_VERSION="(go[0-9.]+)"', golang)
        assert version is not None
        go = next(pin for pin in pins if pin.label == "GO_SHA256")
        self.assertEqual(go.expected, GO_ARM64)
        self.assertEqual(
            go.url,
            f"https://go.dev/dl/{version.group(1)}.linux-arm64.tar.gz",
        )
        self.assertNotIn(GO_AMD64, {pin.expected for pin in pins})
        maven = next(pin for pin in pins if pin.label == "MAVEN_SHA512")
        self.assertEqual(maven.expected, MAVEN_SHA)
        self.assertEqual(maven.url, MAVEN_URL)
        rustc = next(pin for pin in pins if pin.label == "RUSTC_SHA256")
        self.assertEqual(rustc.expected, RUSTC_ARM64)
        self.assertEqual(
            rustc.url,
            "https://static.rust-lang.org/dist/"
            f"rustc-{RUST_VERSION}-aarch64-unknown-linux-gnu.tar.xz",
        )
        self.assertNotIn(RUSTC_AMD64, {pin.expected for pin in pins})

    def test_cloudberry_rocky9_includes_maven_and_x86_go(self) -> None:
        pins = CHECK.collect_pins(
            REPOSITORY / "vm-images/aws/cloudberry/build/rocky9/main.pkr.hcl"
        )
        by_label = {pin.label: pin for pin in pins}
        self.assertEqual(set(by_label), REVIEW_PINS)
        self.assertEqual(by_label["MAVEN_SHA512"].algo, "sha512")
        self.assertEqual(by_label["MAVEN_SHA512"].expected, MAVEN_SHA)
        self.assertEqual(by_label["MAVEN_SHA512"].url, MAVEN_URL)
        self.assertEqual(by_label["GO_SHA256"].expected, GO_AMD64)
        self.assertTrue(by_label["GO_SHA256"].url.endswith(".linux-amd64.tar.gz"))
        self.assertNotIn(GO_ARM64, {pin.expected for pin in pins})

    def test_ubuntu26_gpu_has_no_stored_pins(self) -> None:
        hcl = REPOSITORY / "vm-images/aws/agentic/build/ubuntu26-gpu/main.pkr.hcl"

        def fetch(url: str, _algo: str) -> str:
            raise AssertionError(url)

        code, stdout, stderr = self._run(hcl, fetch)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(stdout.strip(), "pinned checksums: none")
        self.assertEqual(CHECK.collect_pins(hcl), [])


if __name__ == "__main__":
    unittest.main()
