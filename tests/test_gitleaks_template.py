from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "vm-images/common/scripts/system_add_gitleaks.sh"

FAKE_SUDO = """#!/bin/sh
exec "$@"
"""
FAKE_GIT = """#!/bin/sh
if [ "$1" = config ] && [ "$2" = --system ] && [ "$3" = init.templatedir ]; then
  printf '%s\\n' "$4" > "$FAKE_GIT_TEMPLATE_DIR"
  exit 0
fi
echo "unexpected git: $*" >&2
exit 1
"""
FAKE_CURL = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_CURL_LOG"
exit 99
"""


class GitleaksTemplateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self._executable("sudo", FAKE_SUDO)
        self._executable("git", FAKE_GIT)
        self.recorded = self.root / "templatedir"
        self.env = os.environ.copy()
        self.env["PATH"] = f"{self.bin}{os.pathsep}{self.env.get('PATH', '')}"
        self.env["FAKE_GIT_TEMPLATE_DIR"] = str(self.recorded)

    def _executable(self, name: str, content: str) -> None:
        path = self.bin / name
        path.write_text(content)
        path.chmod(0o700)

    def _stock(self, *, exclude: bool) -> Path:
        stock = self.root / "stock"
        (stock / "hooks").mkdir(parents=True)
        (stock / "description").write_text("Unnamed repository\n")
        if exclude:
            info = stock / "info"
            info.mkdir()
            (info / "exclude").write_text("# exclude\n")
        (stock / "hooks" / "pre-commit.sample").write_text("sample\n")
        return stock

    def _install(self, stock: Path, dest: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "bash",
                "-c",
                'source "$1" && install_git_template "$2" "$3"',
                "bash",
                str(SCRIPT),
                str(stock),
                str(dest),
            ],
            env=self.env,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_copy_keeps_stock_files_and_adds_the_hook(self) -> None:
        stock = self._stock(exclude=True)
        dest = self.root / "template"
        result = self._install(stock, dest)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((dest / "description").read_text(), "Unnamed repository\n")
        self.assertEqual((dest / "info" / "exclude").read_text(), "# exclude\n")
        self.assertEqual((dest / "hooks" / "pre-commit.sample").read_text(), "sample\n")
        hook = dest / "hooks" / "pre-commit"
        self.assertIn("gitleaks protect --staged --redact --verbose", hook.read_text())
        self.assertTrue(stat.S_IMODE(hook.stat().st_mode) & stat.S_IXUSR)
        self.assertEqual(self.recorded.read_text().strip(), str(dest))

    def test_incomplete_stock_template_is_refused(self) -> None:
        stock = self._stock(exclude=False)
        dest = self.root / "template"
        dest.mkdir()
        marker = dest / "keep"
        marker.write_text("keep\n")
        result = self._install(stock, dest)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stock git template is incomplete", result.stdout)
        self.assertEqual(marker.read_text(), "keep\n")
        self.assertFalse(self.recorded.exists())

    def test_template_only_refreshes_without_downloading(self) -> None:
        stock = self._stock(exclude=True)
        dest = self.root / "template"
        gitleaks = self.bin / "gitleaks"
        gitleaks.write_text("#!/bin/sh\nexit 0\n")
        gitleaks.chmod(0o700)
        curl_log = self.root / "curl.log"
        self._executable("curl", FAKE_CURL)
        env = self.env.copy()
        env["GITLEAKS_TEMPLATE_ONLY"] = "1"
        env["GITLEAKS_BIN"] = str(gitleaks)
        env["GIT_TEMPLATE_STOCK"] = str(stock)
        env["GIT_TEMPLATE_DEST"] = str(dest)
        env["FAKE_CURL_LOG"] = str(curl_log)
        result = subprocess.run(
            ["bash", str(SCRIPT)],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertFalse(curl_log.exists())
        self.assertEqual((dest / "description").read_text(), "Unnamed repository\n")
        self.assertEqual((dest / "info" / "exclude").read_text(), "# exclude\n")
        self.assertIn(
            "gitleaks protect --staged --redact --verbose",
            (dest / "hooks" / "pre-commit").read_text(),
        )
        self.assertEqual(self.recorded.read_text().strip(), str(dest))

    def test_template_only_refuses_when_gitleaks_is_absent(self) -> None:
        stock = self._stock(exclude=True)
        dest = self.root / "template"
        env = self.env.copy()
        env["GITLEAKS_TEMPLATE_ONLY"] = "1"
        env["GITLEAKS_BIN"] = str(self.root / "missing-gitleaks")
        env["GIT_TEMPLATE_STOCK"] = str(stock)
        env["GIT_TEMPLATE_DEST"] = str(dest)
        result = subprocess.run(
            ["bash", str(SCRIPT)],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("gitleaks is not installed", result.stdout)
        self.assertFalse(dest.exists())

    def test_full_install_reaches_the_download(self) -> None:
        curl_log = self.root / "curl.log"
        self._executable("curl", FAKE_CURL)
        env = self.env.copy()
        env["FAKE_CURL_LOG"] = str(curl_log)
        result = subprocess.run(
            ["bash", str(SCRIPT)],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(curl_log.exists())
        self.assertNotIn("init.templatedir", curl_log.read_text())

    def test_gpu_build_refreshes_the_template_without_reinstalling(self) -> None:
        hcl = (
            REPOSITORY / "vm-images/aws/agentic/build/ubuntu26-gpu/main.pkr.hcl"
        ).read_text()
        refresh = hcl.index("GITLEAKS_TEMPLATE_ONLY=1")
        script = hcl.rindex("system_add_gitleaks.sh", 0, refresh)
        capture = hcl.rindex("system_prepare_image_capture.sh")
        self.assertLess(script, refresh)
        self.assertLess(refresh, capture)
