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

    def test_rocky10_has_no_nodejs(self) -> None:
        targets = ("rocky10", "rocky10-arm64", "debian13", "debian13-arm64")
        for target in targets:
            pkr = (
                REPOSITORY
                / "vm-images/aws/cloudberry/build"
                / target
                / "main.pkr.hcl"
            ).read_text()
            for consumer in (
                "system_add_nodejs.sh",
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
                self.assertNotIn("nodejs:", goss)
                self.assertNotIn("node --version", goss)
                # The shared Java home script requires Java 8, which these
                # targets do not ship.
                self.assertNotIn("common/scripts/system_config_java_home.sh", pkr)
                self.assertIn("system_config_java21_home.sh", pkr)
                self.assertNotIn("system_add_docker.sh", pkr)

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
            # herdr installs system-wide. The provisioner path decides which
            # binary goss must name. A comment that only mentions the script
            # does not count. A chained target with neither provisioner
            # follows base_os.
            kind = self._herdr_install_kind(goss_file.parents[1])
            with self.subTest(target=target, executable="herdr", kind=kind):
                if kind == "core":
                    self.assertIn("/usr/local/bin/herdr-core:", goss)
                    self.assertIn("/usr/local/bin/hc:", goss)
                    self.assertIn(
                        '"/usr/local/bin/hc --version < /dev/null"', goss
                    )
                    self.assertNotIn("/usr/local/bin/herdr:", goss)
                    self.assertNotIn('"/usr/local/bin/herdr --version', goss)
                else:
                    self.assertIn("/usr/local/bin/herdr:", goss)
                    self.assertIn(
                        '"/usr/local/bin/herdr --version < /dev/null"', goss
                    )
                    self.assertNotIn("/usr/local/bin/herdr-core", goss)
                    self.assertNotIn("/usr/local/bin/hc:", goss)

    def _herdr_install_kind(self, target_dir: Path, seen: set[Path] | None = None) -> str:
        if seen is None:
            seen = set()
        if target_dir in seen:
            self.fail(f"herdr base_os cycle at {target_dir}")
        seen.add(target_dir)
        packer = (target_dir / "main.pkr.hcl").read_text()
        core = 'script = "../../../../common/scripts/system_add_herdr_core.sh"'
        legacy = 'script = "../../../../common/scripts/system_add_herdr.sh"'
        has_core = core in packer
        has_legacy = legacy in packer
        if has_core and has_legacy:
            self.fail(f"{target_dir.name} references both herdr installers")
        if has_core:
            return "core"
        if has_legacy:
            return "legacy"
        match = re.search(
            r'variable "base_os" \{\s*type\s*=\s*string\s*default\s*=\s*"([^"]+)"',
            packer,
        )
        if match is None:
            self.fail(
                f"{target_dir.name} installs neither herdr binary and has no base_os"
            )
        base = target_dir.parent / match.group(1)
        if not (base / "main.pkr.hcl").is_file():
            self.fail(f"{target_dir.name} base_os {match.group(1)} has no template")
        return self._herdr_install_kind(base, seen)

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

    def test_metadata_helper_documents_not_publicly_shared_policy(self) -> None:
        helper = (
            REPOSITORY
            / "vm-images/scripts/validate-ami-metadata.py"
        ).read_text()
        self.assertIn("not-publicly-shared", helper.splitlines()[1])


if __name__ == "__main__":
    unittest.main()
