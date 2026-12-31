from __future__ import annotations

from pathlib import Path
import re
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]
# An aws CLI call, bare, path-qualified or quoted (aws ec2 ..., "/usr/bin/aws" s3 ...).
AWS_CLI_INVOCATION = re.compile(r"(?m)(^|[\s;&|(`$\"'])(\S*/)?aws[\"']?\s+[a-z0-9]")


class RepositoryPolicyTests(unittest.TestCase):
    def test_unit_tests_run_on_every_triggering_change(self) -> None:
        import yaml
        workflow = yaml.safe_load(
            (REPOSITORY / ".github/workflows/validate.yml").read_text()
        )
        unit_tests = workflow["jobs"]["unit-tests"]
        self.assertNotIn("if", unit_tests)
        self.assertNotIn("needs", unit_tests)
        commands = [step.get("run", "") for step in unit_tests["steps"]]
        self.assertIn("python3 -m unittest discover -s tests", commands)
        triggers = workflow.get("on", workflow.get(True))
        for event in ("push", "pull_request"):
            with self.subTest(event=event):
                self.assertIn("infra/**", triggers[event]["paths"])

    def test_checkouts_do_not_persist_the_github_token(self) -> None:
        import yaml
        workflow = yaml.safe_load(
            (REPOSITORY / ".github/workflows/validate.yml").read_text()
        )
        for job_name, job in workflow["jobs"].items():
            for step in job["steps"]:
                if str(step.get("uses", "")).startswith("actions/checkout"):
                    with self.subTest(job=job_name):
                        self.assertIs(step["with"]["persist-credentials"], False)

    def test_aws_cli_pattern_catches_bare_and_path_qualified_calls(self) -> None:
        for line in (
            "aws ec2 describe-images",
            "  run: aws sts get-caller-identity",
            "/usr/bin/aws s3 ls",
            "x=$(/usr/local/bin/aws ec2 describe-vpcs)",
            'bash -c "aws ssm get-parameter"',
            '"/usr/bin/aws" ec2 describe-images',
            "'./aws' sts get-caller-identity",
        ):
            with self.subTest(line=line):
                self.assertIsNotNone(AWS_CLI_INVOCATION.search(line))
        for line in ("GitHub has no AWS access.", "awscli", "AWS_REGION: us-west-2"):
            with self.subTest(line=line):
                self.assertIsNone(AWS_CLI_INVOCATION.search(line))

    def test_github_workflows_never_reach_aws(self) -> None:
        # Builds run locally in Synx Engineering; GitHub holds no AWS access.
        workflows_dir = REPOSITORY / ".github/workflows"
        workflows = sorted(
            [*workflows_dir.glob("*.yml"), *workflows_dir.glob("*.yaml")]
        )
        self.assertEqual([path.name for path in workflows], ["validate.yml"])
        aws_cli = AWS_CLI_INVOCATION
        for workflow_path in workflows:
            workflow = workflow_path.read_text()
            with self.subTest(workflow=workflow_path.name):
                for forbidden in (
                    "configure-aws-credentials",
                    "secrets.",
                    "id-token",
                    "packer build",
                    "packer-build-and-test.sh",
                ):
                    self.assertNotIn(forbidden, workflow)
                self.assertIsNone(aws_cli.search(workflow))

    def test_docs_describe_private_only_builds(self) -> None:
        for relative in ("README.md", ".github/workflows/README.md"):
            content = (REPOSITORY / relative).read_text().lower()
            with self.subTest(document=relative):
                self.assertNotIn("make ami public", content)
                self.assertNotIn("make public", content)
                self.assertIn("private", content)

    def test_hermes_directory_is_ignored(self) -> None:
        patterns = (REPOSITORY / ".gitignore").read_text().splitlines()
        self.assertIn(".hermes/", patterns)

    def test_change_detection_fetches_and_diffs_pull_request_shas(self) -> None:
        workflow = (
            REPOSITORY / ".github/workflows/validate.yml"
        ).read_text()
        self.assertIn("fetch-depth: 0", workflow)
        # Pushes diff the whole push, not only the last commit.
        self.assertIn("github.event.before", workflow)
        self.assertNotIn("HEAD~1", workflow)
        self.assertIn("github.event.pull_request.base.sha", workflow)
        self.assertIn("github.event.pull_request.head.sha", workflow)
        self.assertNotIn("origin/${{ github.base_ref }}...HEAD", workflow)

    def test_retired_elastic_platform_is_not_an_active_target(self) -> None:
        # Split the retired name so this test does not count itself as an
        # active configuration reference.
        retired = "al2023" + "-synxdb-elastic"
        self.assertFalse(
            (REPOSITORY / "vm-images/aws/cloudberry/build" / retired).exists()
        )
        self.assertFalse(
            (REPOSITORY / "vm-images/aws/synxdb-cloud/build" / retired).exists()
        )
        active_configuration = (
            REPOSITORY
            / "vm-images/scripts/packer-build-and-test.sh"
        ).read_text()
        active_configuration += (
            REPOSITORY / "tests/test_packer_template_security.py"
        ).read_text()
        for workflow in (REPOSITORY / ".github/workflows").glob("*.yml"):
            active_configuration += workflow.read_text()
        self.assertNotIn(retired, active_configuration)

    def test_retired_rocky8_platform_is_not_an_active_target(self) -> None:
        # Split the retired name so this test does not count itself as an
        # active configuration reference.
        retired = "rocky" + "8"
        self.assertFalse(
            (REPOSITORY / "vm-images/aws/cloudberry/build" / retired).exists()
        )
        self.assertFalse(
            (REPOSITORY / "vm-images/aws/synxdb-cloud/build" / retired).exists()
        )

        active_surfaces = [
            REPOSITORY
            / "vm-images/scripts/packer-build-and-test.sh",
            REPOSITORY / "tests/test_packer_template_security.py",
            REPOSITORY / "README.md",
            REPOSITORY / "CLAUDE.md",
            REPOSITORY / ".github/workflows/README.md",
            REPOSITORY
            / "vm-images/common/tests/README.md",
            *(REPOSITORY / ".github/workflows").glob("*.yml"),
        ]
        # Deliberate retirement/history wording is allowed; stale operational
        # references anywhere else are not.
        allowed_indicators = (
            "retired",
            "archived",
            "recoverable",
            "history",
            "historical",
        )

        # Catch both "rocky8" and spaced forms like "Rocky 8/9/10".
        variants = (retired, "rocky 8")
        for surface in active_surfaces:
            for line_number, line in enumerate(surface.read_text().splitlines(), 1):
                lowered = line.lower()
                if any(variant in lowered for variant in variants) and not any(
                    indicator in lowered for indicator in allowed_indicators
                ):
                    self.fail(
                        f"stale active reference to {retired!r} at "
                        f"{surface}:{line_number}: {line!r}"
                    )

    def test_debian_and_rocky10_install_node26_without_agent_tooling(self) -> None:
        targets = ("rocky10", "rocky10-arm64", "debian13", "debian13-arm64")
        for target in targets:
            pkr = (
                REPOSITORY
                / "vm-images/aws/cloudberry/build"
                / target
                / "main.pkr.hcl"
            ).read_text()
            for consumer in (
                "system_add_pi.sh",
                "system_add_ai_toolchain.sh",
                "system_add_omnigent.sh",
            ):
                with self.subTest(target=target, consumer=consumer):
                    self.assertNotIn(consumer, pkr)

            goss = (
                REPOSITORY
                / "vm-images/aws/cloudberry/build"
                / target
                / "tests/goss.yaml"
            ).read_text()
            with self.subTest(target=target):
                self.assertIn("system_add_nodejs.sh", pkr)
                self.assertIn("common-node.yaml", goss)
                self.assertNotIn("nodejs:", goss)
                self.assertNotIn("node --version", goss)
                # The shared Java home script requires Java 8, which these
                # targets do not ship.
                self.assertNotIn("common/scripts/system_config_java_home.sh", pkr)
                self.assertIn("system_config_java21_home.sh", pkr)
                self.assertIn("system_add_maven.sh", pkr)
                self.assertIn("system_add_docker.sh", pkr)
                self.assertIn("common-docker.yaml", goss)
                self.assertIn("docker-ce:", goss)
                self.assertIn("Apache Maven 3.10.3", goss)
                if target.startswith("rocky10"):
                    self.assertIn("system_add_rocky10_docker_kernel.sh", pkr)
                    self.assertIn("expect_disconnect", pkr)
                else:
                    self.assertNotIn("system_add_rocky10_docker_kernel.sh", pkr)
        rocky9 = (
            REPOSITORY / "vm-images/aws/cloudberry/build/rocky9/main.pkr.hcl"
        ).read_text()
        rocky9_goss = (
            REPOSITORY / "vm-images/aws/cloudberry/build/rocky9/tests/goss.yaml"
        ).read_text()
        self.assertIn("system_add_nodejs.sh", rocky9)
        self.assertIn("common-node.yaml", rocky9_goss)

    def test_debian_docker_install_skips_the_removed_trixie_package(self) -> None:
        script = (
            REPOSITORY / "vm-images/common/scripts/system_add_docker.sh"
        ).read_text()
        ubuntu = script.split("ubuntu)", 1)[1].split("debian)", 1)[0]
        debian = script.split("debian)", 1)[1].split("rocky|rhel|centos)", 1)[0]
        debian_installs = [
            line
            for line in debian.splitlines()
            if "apt-get install" in line and not line.strip().startswith("#")
        ]
        self.assertIn("software-properties-common", ubuntu)
        self.assertTrue(debian_installs)
        for line in debian_installs:
            self.assertNotIn("software-properties-common", line)
        self.assertIn("lsb-release", debian)
        self.assertIn("gnupg", debian)

    def test_synxdb_cloud_templates_require_no_cloudsmith_variables(self) -> None:
        templates = sorted(
            (REPOSITORY / "vm-images/aws/synxdb-cloud/build").glob(
                "*/main.pkr.hcl"
            )
        )
        self.assertGreater(len(templates), 0)
        for template in templates:
            content = template.read_text()
            with self.subTest(template=template.parent.name):
                self.assertNotIn('variable "cloudsmith_user"', content)
                self.assertNotIn('variable "cloudsmith_token"', content)
                self.assertNotIn("var.cloudsmith_user", content)
                self.assertNotIn("var.cloudsmith_token", content)

        for name in ("validate.yml",):
            workflow = (REPOSITORY / ".github/workflows" / name).read_text()
            with self.subTest(workflow=name):
                self.assertNotIn("PKR_VAR_cloudsmith_user", workflow)
                self.assertNotIn("PKR_VAR_cloudsmith_token", workflow)

    def test_dynamic_matrix_selects_targets_from_hcl_references(self) -> None:
        import json
        import subprocess
        script = REPOSITORY / ".github/scripts/compute-build-matrix.sh"
        self.assertTrue(script.exists())
        out = subprocess.run(
            ["bash", str(script)],
            input="vm-images/common/scripts/system_add_goss.sh\n",
            capture_output=True, text=True, cwd=REPOSITORY, check=True,
        ).stdout
        names = {(b["family"], b["name"]) for b in json.loads(out)["build"]}
        expected = set()
        for template in REPOSITORY.glob("vm-images/aws/*/build/*/main.pkr.hcl"):
            if "system_add_goss.sh" in template.read_text():
                expected.add((template.parents[2].name, template.parent.name))
        self.assertTrue(expected)
        self.assertEqual(names, expected)

    def test_matrix_selects_all_targets_on_request(self) -> None:
        import json
        import subprocess
        script = REPOSITORY / ".github/scripts/compute-build-matrix.sh"
        out = subprocess.run(
            ["bash", str(script), "--all"],
            input="", capture_output=True, text=True, cwd=REPOSITORY, check=True,
        ).stdout
        names = {(b["family"], b["name"]) for b in json.loads(out)["build"]}
        expected = {
            (template.parents[2].name, template.parent.name)
            for template in REPOSITORY.glob("vm-images/aws/*/build/*/main.pkr.hcl")
        }
        self.assertEqual(names, expected)

    def test_deleted_common_script_selects_templates_that_reference_it(self) -> None:
        import json
        import subprocess
        import tempfile
        script = REPOSITORY / ".github/scripts/compute-build-matrix.sh"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, body in (
                ("uses", 'script = "../../../../common/scripts/gone.sh"\n'),
                ("other", 'script = "../../../../common/scripts/kept.sh"\n'),
            ):
                target = root / "vm-images/aws/fam/build" / name
                target.mkdir(parents=True)
                (target / "main.pkr.hcl").write_text(body)
            (root / "vm-images/common/scripts").mkdir(parents=True)
            out = subprocess.run(
                ["bash", str(script)],
                input="vm-images/common/scripts/gone.sh\n",
                capture_output=True, text=True, cwd=root, check=True,
            ).stdout
        names = {b["name"] for b in json.loads(out)["build"]}
        self.assertEqual(names, {"uses"})

    def test_agentic_goss_covers_ai_toolchain_executables(self) -> None:
        toolchain = (
            REPOSITORY
            / "vm-images/common/scripts"
            / "system_add_ai_toolchain.sh"
        ).read_text()
        # The installer hard-fails unless every binary in this loop exists;
        # goss must verify each of them (and its version command) too.
        verification_loop = toolchain.split("for BIN in", 1)[1].split("do", 1)[0]
        suffixes = sorted(
            set(re.findall(r'"\$\{USER_HOME\}/([^"]+)"', verification_loop))
        )
        self.assertTrue(suffixes)
        goss_files = sorted(
            REPOSITORY.glob("vm-images/aws/agentic/build/*/tests/goss.yaml")
        )
        self.assertTrue(goss_files)
        for goss_file in goss_files:
            goss = goss_file.read_text()
            target = goss_file.parents[1].name
            for suffix in suffixes:
                path = f"/home/ubuntu/{suffix}"
                with self.subTest(target=target, executable=path):
                    self.assertIn(path, goss)
            # herdr installs system-wide. Active shell provisioners decide
            # which binary goss must name. Comments do not count. A chained
            # target with neither provisioner follows base_os.
            kind = self._herdr_install_kind(goss_file.parents[1])
            files, commands = self._goss_sections(goss)
            with self.subTest(target=target, executable="herdr", kind=kind):
                if kind == "core":
                    self._assert_core_herdr(files, commands)
                else:
                    self._assert_legacy_herdr(files, commands)

    def _hcl_without_comments(self, text: str) -> str:
        out: list[str] = []
        i = 0
        while i < len(text):
            ch = text[i]
            if ch == '"':
                out.append(ch)
                i += 1
                while i < len(text):
                    out.append(text[i])
                    if text[i] == "\\":
                        i += 1
                        if i < len(text):
                            out.append(text[i])
                    elif text[i] == '"':
                        i += 1
                        break
                    i += 1
                continue
            if ch == "#":
                while i < len(text) and text[i] != "\n":
                    i += 1
                continue
            if text.startswith("//", i):
                i += 2
                while i < len(text) and text[i] != "\n":
                    i += 1
                continue
            if text.startswith("/*", i):
                # Keep a space so provisioner/* note */shell stays two tokens.
                out.append(" ")
                end = text.find("*/", i + 2)
                i = len(text) if end < 0 else end + 2
                continue
            out.append(ch)
            i += 1
        return "".join(out)

    def _hcl_tokens(self, text: str) -> list[tuple[str, str]]:
        code = self._hcl_without_comments(text)
        tokens: list[tuple[str, str]] = []
        i = 0
        while i < len(code):
            ch = code[i]
            if ch.isspace():
                i += 1
                continue
            if ch == '"':
                i += 1
                chars: list[str] = []
                while i < len(code):
                    if code[i] == "\\" and i + 1 < len(code):
                        chars.append(code[i + 1])
                        i += 2
                        continue
                    if code[i] == '"':
                        i += 1
                        break
                    chars.append(code[i])
                    i += 1
                tokens.append(("str", "".join(chars)))
                continue
            if ch in "{}[]=,":
                tokens.append(("punct", ch))
                i += 1
                continue
            end = i + 1
            while end < len(code) and not code[end].isspace() and code[end] not in '{}[]=,"':
                end += 1
            tokens.append(("ident", code[i:end]))
            i = end
        return tokens

    def _take_block(
        self, tokens: list[tuple[str, str]], start: int
    ) -> tuple[list[tuple[str, str]], int]:
        depth = 1
        body: list[tuple[str, str]] = []
        i = start
        while i < len(tokens):
            if tokens[i] == ("punct", "{"):
                depth += 1
            elif tokens[i] == ("punct", "}"):
                depth -= 1
                if depth == 0:
                    return body, i + 1
            body.append(tokens[i])
            i += 1
        self.fail("HCL block does not close")
        return body, i

    def _attribute_strings(
        self, body: list[tuple[str, str]], name: str
    ) -> list[str]:
        found: list[str] = []
        depth = 0
        i = 0
        while i < len(body):
            kind, value = body[i]
            if kind == "punct" and value == "{":
                depth += 1
            elif kind == "punct" and value == "}":
                depth -= 1
            elif (
                depth == 0
                and kind == "ident"
                and value == name
                and i + 1 < len(body)
                and body[i + 1] == ("punct", "=")
            ):
                if i + 2 >= len(body):
                    self.fail(f"HCL attribute {name} has no value")
                value_kind, value_text = body[i + 2]
                if value_kind == "str":
                    found.append(value_text)
                    i += 3
                    continue
                if value_text == "[":
                    i += 3
                    while i < len(body) and body[i] != ("punct", "]"):
                        if body[i][0] == "str":
                            found.append(body[i][1])
                        i += 1
                    i += 1
                    continue
            i += 1
        return found

    def _shell_script_basenames(self, text: str) -> list[str]:
        tokens = self._hcl_tokens(text)
        names: list[str] = []
        i = 0
        while i < len(tokens):
            label = tokens[i + 1] if i + 1 < len(tokens) else None
            if (
                tokens[i] == ("ident", "provisioner")
                and label in {("str", "shell"), ("ident", "shell")}
                and i + 2 < len(tokens)
                and tokens[i + 2] == ("punct", "{")
            ):
                body, i = self._take_block(tokens, i + 3)
                for path in self._attribute_strings(body, "script"):
                    names.append(Path(path).name)
                for path in self._attribute_strings(body, "scripts"):
                    names.append(Path(path).name)
                continue
            i += 1
        return names

    def _base_os_default(self, text: str) -> str | None:
        tokens = self._hcl_tokens(text)
        i = 0
        while i < len(tokens):
            if (
                tokens[i] == ("ident", "variable")
                and i + 2 < len(tokens)
                and tokens[i + 1] == ("str", "base_os")
                and tokens[i + 2] == ("punct", "{")
            ):
                body, _end = self._take_block(tokens, i + 3)
                defaults = self._attribute_strings(body, "default")
                return defaults[0] if defaults else None
            i += 1
        return None

    def _goss_sections(self, text: str) -> tuple[dict, dict]:
        import yaml

        doc = yaml.safe_load(text) or {}
        files = doc.get("file") or {}
        commands = doc.get("command") or {}
        if not isinstance(files, dict) or not isinstance(commands, dict):
            self.fail("goss file or command section is not a mapping")
        return files, commands

    def _effective_command(self, key: object, body: object) -> tuple[str, object]:
        if not isinstance(body, dict):
            self.fail(f"goss command {key} is not a mapping")
        status = body.get("exit-status")
        override = body.get("exec")
        if override not in (None, ""):
            if not isinstance(override, str):
                self.fail(f"goss exec for {key} is not a string")
            return override, status
        return str(key), status

    def _command_argv(self, command: str) -> list[str]:
        import shlex

        try:
            return shlex.split(command, posix=True)
        except ValueError:
            self.fail(f"goss command cannot be parsed: {command}")
            return []

    def _strip_shell_comment(self, command: str) -> str:
        out: list[str] = []
        quote = ""
        i = 0
        while i < len(command):
            ch = command[i]
            if quote:
                out.append(ch)
                if ch == quote:
                    quote = ""
                i += 1
                continue
            if ch in "\"'":
                quote = ch
                out.append(ch)
                i += 1
                continue
            if ch == "#":
                while i < len(command) and command[i] != "\n":
                    i += 1
                continue
            out.append(ch)
            i += 1
        return "".join(out)

    def _shell_argv(self, command: str) -> list[list[str]]:
        text = self._strip_shell_comment(command)
        parts: list[str] = []
        buf: list[str] = []
        quote = ""
        i = 0
        while i < len(text):
            ch = text[i]
            if quote:
                buf.append(ch)
                if ch == quote:
                    quote = ""
                i += 1
                continue
            if ch in "\"'":
                quote = ch
                buf.append(ch)
                i += 1
                continue
            if text.startswith("&&", i) or text.startswith("||", i):
                parts.append("".join(buf))
                buf = []
                i += 2
                continue
            if ch in ";\n|&":
                parts.append("".join(buf))
                buf = []
                i += 1
                continue
            buf.append(ch)
            i += 1
        parts.append("".join(buf))
        found = []
        for part in parts:
            if part.strip():
                argv = self._command_argv(part.strip())
                if argv:
                    found.append(argv)
        return found

    def _standalone_argv(self, command: str) -> list[str] | None:
        # The positive check is one command. The images use "< /dev/null".
        if re.search(r"&&|\|\||[|;&#\n]", command):
            return None
        return self._command_argv(command.strip())

    def _is_version_argv(self, argv: list[str], binary: str) -> bool:
        if not argv or argv[0] != binary:
            return False
        return argv[1:] in (["--version"], ["--version", "<", "/dev/null"])

    def _assert_version(
        self,
        commands: dict,
        binary: str,
        rejected: tuple[str, ...],
    ) -> None:
        rows = []
        for key, body in commands.items():
            if isinstance(body, dict) and body.get("skip") is True:
                continue
            rows.append(self._effective_command(key, body))
        versions = []
        for command, status in rows:
            argv = self._standalone_argv(command)
            if argv is None:
                continue
            if status == 0 and self._is_version_argv(argv, binary):
                versions.append(command)
        self.assertTrue(versions, f"missing {binary} --version")
        for command, _status in rows:
            for argv in self._shell_argv(command):
                if argv[0] in rejected:
                    self.fail(f"{command} runs {argv[0]}")

    def _assert_core_herdr(self, files: dict, commands: dict) -> None:
        core = "/usr/local/bin/herdr-core"
        link = "/usr/local/bin/hc"
        self.assertEqual(files[core].get("exists"), True)
        self.assertEqual(files[core].get("filetype"), "file")
        self.assertEqual(files[link].get("exists"), True)
        self.assertEqual(files[link].get("filetype"), "symlink")
        self.assertEqual(files[link].get("linked-to"), "herdr-core")
        self.assertNotIn("/usr/local/bin/herdr", files)
        self._assert_version(commands, link, ("/usr/local/bin/herdr",))

    def _assert_legacy_herdr(self, files: dict, commands: dict) -> None:
        binary = "/usr/local/bin/herdr"
        self.assertEqual(files[binary].get("exists"), True)
        self.assertEqual(files[binary].get("filetype"), "file")
        self.assertNotIn("/usr/local/bin/herdr-core", files)
        self.assertNotIn("/usr/local/bin/hc", files)
        self._assert_version(
            commands,
            binary,
            ("/usr/local/bin/hc", "/usr/local/bin/herdr-core"),
        )

    def _herdr_install_kind(self, target_dir: Path, seen: set[Path] | None = None) -> str:
        if seen is None:
            seen = set()
        if target_dir in seen:
            self.fail(f"herdr base_os cycle at {target_dir}")
        seen.add(target_dir)
        packer = (target_dir / "main.pkr.hcl").read_text()
        names = self._shell_script_basenames(packer)
        has_core = "system_add_herdr_core.sh" in names
        has_legacy = "system_add_herdr.sh" in names
        if has_core and has_legacy:
            self.fail(f"{target_dir.name} references both herdr installers")
        if has_core:
            return "core"
        if has_legacy:
            return "legacy"
        base_os = self._base_os_default(packer)
        if base_os is None:
            self.fail(
                f"{target_dir.name} installs neither herdr binary and has no base_os"
            )
        base = target_dir.parent / base_os
        if not (base / "main.pkr.hcl").is_file():
            self.fail(f"{target_dir.name} base_os {base_os} has no template")
        return self._herdr_install_kind(base, seen)

    def test_herdr_installer_scan_ignores_comments_and_reads_scripts(self) -> None:
        commented = """
        # provisioner "shell" {
        #   script = "../../../../common/scripts/system_add_herdr_core.sh"
        # }
        provisioner "shell" {
          script = "../../../../common/scripts/system_add_herdr.sh"
        }
        """
        self.assertEqual(
            self._shell_script_basenames(commented),
            ["system_add_herdr.sh"],
        )
        listed = """
        provisioner "shell" {
          scripts = [
            "../../../../common/scripts/system_add_herdr_core.sh",
          ]
        }
        // script = "../../../../common/scripts/system_add_herdr.sh"
        """
        self.assertEqual(
            self._shell_script_basenames(listed),
            ["system_add_herdr_core.sh"],
        )
        chained = """
        variable "base_os" {
          # default = "ubuntu26"
          type    = string
          default = "ubuntu26-arm64"
        }
        """
        self.assertEqual(self._base_os_default(chained), "ubuntu26-arm64")
        spaced = """
        provisioner  "shell" {
          script = "../../../../common/scripts/system_add_herdr.sh"
        }
        provisioner "shell" {
          script = "../../../../common/scripts/system_add_herdr_core.sh"
        }
        """
        self.assertEqual(
            self._shell_script_basenames(spaced),
            ["system_add_herdr.sh", "system_add_herdr_core.sh"],
        )
        nested = """
        variable "base_os" {
          type = string
          default = "ubuntu26"
          validation {
            condition = true
            error_message = "no"
          }
        }
        """
        self.assertEqual(self._base_os_default(nested), "ubuntu26")
        unquoted = """
        provisioner shell {
          script = "../../../../common/scripts/system_add_herdr.sh"
        }
        provisioner "shell" {
          script = "../../../../common/scripts/system_add_herdr_core.sh"
        }
        """
        self.assertEqual(
            self._shell_script_basenames(unquoted),
            ["system_add_herdr.sh", "system_add_herdr_core.sh"],
        )
        commented_label = """
        provisioner/* note */shell {
          script = "../../../../common/scripts/system_add_herdr.sh"
        }
        provisioner "shell" {
          script = "../../../../common/scripts/system_add_herdr_core.sh"
        }
        """
        self.assertEqual(
            self._shell_script_basenames(commented_label),
            ["system_add_herdr.sh", "system_add_herdr_core.sh"],
        )

    def test_goss_herdr_entries_come_from_mappings(self) -> None:
        legacy = """
        file:
          # /usr/local/bin/herdr-core:
          /usr/local/bin/herdr:
            exists: true
            filetype: file
        command:
          # "/usr/local/bin/hc --version < /dev/null":
          "/usr/local/bin/herdr --version < /dev/null":
            exit-status: 0
        """
        self._assert_legacy_herdr(*self._goss_sections(legacy))
        core = """
        file:
          /usr/local/bin/herdr-core:
            exists: true
            filetype: file
          /usr/local/bin/hc:
            exists: true
            filetype: symlink
            linked-to: herdr-core
        command:
          "/usr/local/bin/hc --version < /dev/null":
            exit-status: 0
        """
        self._assert_core_herdr(*self._goss_sections(core))
        overridden = """
        file:
          /usr/local/bin/herdr-core:
            exists: true
            filetype: file
          /usr/local/bin/hc:
            exists: true
            filetype: symlink
            linked-to: herdr-core
        command:
          "/usr/local/bin/hc --version < /dev/null":
            exit-status: 0
            exec: "true"
          "/usr/local/bin/herdr --version":
            exit-status: 0
        """
        with self.assertRaises(AssertionError):
            self._assert_core_herdr(*self._goss_sections(overridden))
        stale_hc = """
        file:
          /usr/local/bin/herdr:
            exists: true
            filetype: file
        command:
          "/usr/local/bin/herdr --version < /dev/null":
            exit-status: 0
          "/usr/local/bin/hc --version":
            exit-status: 0
        """
        with self.assertRaises(AssertionError):
            self._assert_legacy_herdr(*self._goss_sections(stale_hc))
        echoed = """
        file:
          /usr/local/bin/herdr-core:
            exists: true
            filetype: file
          /usr/local/bin/hc:
            exists: true
            filetype: symlink
            linked-to: herdr-core
        command:
          "show hc":
            exit-status: 0
            exec: "echo /usr/local/bin/hc --version"
          "skipped":
            exit-status: 0
            skip: true
            exec: "/usr/local/bin/hc --version"
        """
        with self.assertRaises(AssertionError):
            self._assert_core_herdr(*self._goss_sections(echoed))
        mentioned = """
        file:
          /usr/local/bin/herdr:
            exists: true
            filetype: file
        command:
          "/usr/local/bin/herdr --version < /dev/null":
            exit-status: 0
          "absent":
            exit-status: 0
            exec: "test ! -e /usr/local/bin/herdr"
        """
        self._assert_legacy_herdr(*self._goss_sections(mentioned))
        split_version = """
        file:
          /usr/local/bin/herdr-core:
            exists: true
            filetype: file
          /usr/local/bin/hc:
            exists: true
            filetype: symlink
            linked-to: herdr-core
        command:
          "not a version":
            exit-status: 0
            exec: "/usr/local/bin/hc --help < /dev/null && echo --version"
        """
        with self.assertRaises(AssertionError):
            self._assert_core_herdr(*self._goss_sections(split_version))
        chained_other = """
        file:
          /usr/local/bin/herdr:
            exists: true
            filetype: file
        command:
          "/usr/local/bin/herdr --version < /dev/null && /usr/local/bin/hc --version":
            exit-status: 0
        """
        with self.assertRaises(AssertionError):
            self._assert_legacy_herdr(*self._goss_sections(chained_other))
        commented = """
        file:
          /usr/local/bin/herdr-core:
            exists: true
            filetype: file
          /usr/local/bin/hc:
            exists: true
            filetype: symlink
            linked-to: herdr-core
        command:
          "commented version":
            exit-status: 0
            exec: "true && /usr/local/bin/hc --help # --version"
          "short circuit":
            exit-status: 0
            exec: "false && /usr/local/bin/hc --version || true"
        """
        with self.assertRaises(AssertionError):
            self._assert_core_herdr(*self._goss_sections(commented))
        extra_legacy = """
        file:
          /usr/local/bin/herdr-core:
            exists: true
            filetype: file
          /usr/local/bin/hc:
            exists: true
            filetype: symlink
            linked-to: herdr-core
        command:
          "/usr/local/bin/hc --version < /dev/null":
            exit-status: 0
          "also legacy":
            exit-status: 0
            exec: "true && /usr/local/bin/herdr --version"
        """
        with self.assertRaises(AssertionError):
            self._assert_core_herdr(*self._goss_sections(extra_legacy))
        extra_core = """
        file:
          /usr/local/bin/herdr:
            exists: true
            filetype: file
        command:
          "/usr/local/bin/herdr --version < /dev/null":
            exit-status: 0
          "also core":
            exit-status: 0
            exec: "true && /usr/local/bin/hc --version"
        """
        with self.assertRaises(AssertionError):
            self._assert_legacy_herdr(*self._goss_sections(extra_core))
        commented_line = """
        file:
          /usr/local/bin/herdr-core:
            exists: true
            filetype: file
          /usr/local/bin/hc:
            exists: true
            filetype: symlink
            linked-to: herdr-core
        command:
          "/usr/local/bin/hc --version < /dev/null":
            exit-status: 0
          "next line":
            exit-status: 0
            exec: |
              true # prerequisite
              /usr/local/bin/herdr --version
        """
        with self.assertRaises(AssertionError):
            self._assert_core_herdr(*self._goss_sections(commented_line))

    def test_ai_tooling_ships_only_in_agentic_family(self) -> None:
        ai_scripts = [
            "system_add_claude.sh", "system_configure_claude.sh",
            "system_add_opencode.sh", "system_add_omnigent.sh",
            "system_add_pi.sh", "system_add_gastown.sh",
            "system_add_beads.sh", "system_add_herdr.sh",
            "system_add_herdr_core.sh",
            "system_add_ai_toolchain.sh",
        ]
        templates = sorted(REPOSITORY.glob("vm-images/aws/*/build/*/main.pkr.hcl"))
        self.assertTrue(templates)
        for template in templates:
            family = template.parents[2].name
            if family == "agentic":
                continue
            content = template.read_text()
            for script in ai_scripts:
                if family == "partner-workstation" and script == "system_add_claude.sh":
                    continue
                with self.subTest(template=str(template), script=script):
                    self.assertNotIn(script, content)

    def test_partner_workstation_login_path_includes_usr_local_bin(self) -> None:
        template = (
            REPOSITORY / "vm-images/aws/partner-workstation/build/rocky9/main.pkr.hcl"
        ).read_text()
        self.assertIn("scripts/system_add_login_path.sh", template)
        goss = (
            REPOSITORY
            / "vm-images/aws/partner-workstation/build/rocky9/tests/goss.yaml"
        ).read_text()
        self.assertIn("/etc/profile.d/00-usr-local-bin.sh", goss)
        login = "sudo -n -iu rocky bash -lc 'command -v kubectl'"
        self.assertIn(login, goss)
        self.assertNotIn("PATH=", goss.split(login, 1)[1].split("\n", 1)[0])

    def test_template_comments_explain_description_omission_without_version_pin(self) -> None:
        for template in sorted(
            REPOSITORY.glob("vm-images/aws/*/build/*/main.pkr.hcl")
        ):
            content = template.read_text()
            with self.subTest(template=template.parent.name):
                self.assertIn(
                    "Omit ami_description: it would call denied "
                    "ModifyImageAttribute.",
                    content,
                )
                self.assertNotIn("amazon v1.8.2", content)

    def test_ubuntu26_root_is_32_gib_so_rust_fits_beside_swap(self) -> None:
        def volume_size(relative: str) -> int:
            content = (REPOSITORY / relative).read_text()
            match = re.search(r"volume_size\s*=\s*(\d+)", content)
            self.assertIsNotNone(match)
            return int(match.group(1))

        ubuntu = volume_size("vm-images/aws/agentic/build/ubuntu26/main.pkr.hcl")
        arm = volume_size("vm-images/aws/agentic/build/ubuntu26-arm64/main.pkr.hcl")
        gpu = volume_size("vm-images/aws/agentic/build/ubuntu26-gpu/main.pkr.hcl")
        self.assertEqual(ubuntu, 32)
        self.assertEqual(arm, 32)
        self.assertGreaterEqual(gpu, ubuntu)
        goss = (REPOSITORY / "vm-images/common/tests/common-rust.yaml").read_text()
        self.assertIn('stdout: ["rustfmt 1.12.0"]', goss)
        self.assertNotIn("rustfmt 1.101.0", goss)
        self.assertIn("/opt/cargo/bin/rustup", goss)
        self.assertIn("4fe83d837d4fb63f0c49e9bf5c74ea07cb8ced25", goss)
        self.assertNotIn("/opt/rust/bin", goss)
        script = (REPOSITORY / "vm-images/common/scripts/system_add_rust.sh").read_text()
        self.assertIn('RUST_VERSION="1.101.0"', script)
        self.assertIn("--no-modify-path", script)
        self.assertIn("--profile minimal", script)
        self.assertIn("--component rustfmt,clippy", script)
        self.assertIn('init="${tmp}/rustup-init"', script)
        self.assertIn('export PATH="/opt/cargo/bin:$PATH"', script)
        self.assertNotIn("--prefix=/opt/rust", script)
        self.assertNotIn("--default-toolchain stable", script)
        node = (REPOSITORY / "vm-images/common/scripts/system_add_nodejs.sh").read_text()
        self.assertIn('"version":"v26\\.', node)
        self.assertNotIn("v22.", node)
        self.assertIn("sudo dnf install -y libatomic", node)
        self.assertIn("sudo pacman -S --noconfirm --needed libatomic", node)
        self.assertIn("--keep-directory-symlink", node)
        for goss_path in REPOSITORY.glob("vm-images/**/tests/goss.yaml"):
            self.assertNotIn('["v22."]', goss_path.read_text(), goss_path)

    def test_metadata_helper_documents_not_publicly_shared_policy(self) -> None:
        helper = (
            REPOSITORY
            / "vm-images/scripts/validate-ami-metadata.py"
        ).read_text()
        self.assertIn("not-publicly-shared", helper.splitlines()[1])


if __name__ == "__main__":
    unittest.main()
