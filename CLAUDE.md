# Cloudberry Image Factory - Claude AI Context

This file provides context and guidelines for Claude AI when working on this project.

## Interaction Model

**User provides:** Requirements, corrections, context, commands
**AI provides:** Analysis, implementation, technical details, solutions

**Treat this interaction as:**
- Command-line tool (input → output)
- Code review session (direct technical feedback)
- Engineering collaboration (skip social protocols)

**Communication guidelines:**
- No apologies, validation, or emotional language
- No "please" or "thank you" required from user
- Direct commands preferred ("Do X" not "Could you please do X")
- Skip meta-commentary about the conversation
- State facts or acknowledge uncertainty directly (no hedging with "I think", "perhaps", "maybe")
- Treat interruptions/corrections as normal input refinement
- Focus on: problem → analysis → solution
- Eliminate social pleasantries and relationship maintenance
- Do not make assumptions - verify facts by reading files/code
- When in doubt, ask
- Skip acknowledgment phrases ("Understood", "Got it", "Will do")

## Project Overview

This is a Packer-based infrastructure project for building development-optimized, private-only Amazon Machine Images (AMIs) on AWS. It is organized by **family** — a family is a product line (`cloudberry`, `synxdb-cloud`, `agentic`, `partner-workstation`, `archlinux`) that builds AMIs across one or more OS targets, with automated Goss testing.

**All AMI builds are started locally** and run in Synx Engineering (`260369602265`, `us-west-2`) with `AWS_PROFILE=synx-engineering`. GitHub Actions (`validate.yml`) runs only offline checks — unit tests and `packer validate` — and has no AWS access.

## Repository Layout

```
vm-images/
├── scripts/                          # Build scripts (shared by every family)
│   ├── packer-build-and-test.sh      # Build, test, tag PASSED or discard FAILED, cleanup
│   ├── arch-seed.sh                  # Private Arch seed AMI (x86_64 or aarch64), from a tarball
│   ├── arch-seed-guest.sh            # Root volume build, run on the seed helper
│   ├── check-pinned-checksums.py     # Stored checksums for this target, before any AWS call
│   ├── private-runtime-key.py        # Temporary SSH key handling
│   └── validate-ami-metadata.py      # Confirms AMI is not-publicly-shared
├── common/
│   ├── scripts/                      # Shared provisioners (61 scripts)
│   └── tests/                        # Shared Goss fragments (gossfile includes)
└── aws/
    ├── cloudberry/build/{rocky9,rocky10,rocky10-arm64,debian13,debian13-arm64}/
    ├── synxdb-cloud/build/{al2023,rocky9,rocky10,ubuntu24}/
    ├── partner-workstation/build/rocky9/
    ├── agentic/build/{ubuntu26,ubuntu26-arm64,ubuntu26-gpu}/
    └── archlinux/build/{arch,arch-arm64}/
        # Each build directory contains:
        #   main.pkr.hcl   - Packer configuration
        #   scripts/       - OS-specific scripts
        #   tests/goss.yaml - Validation tests
```

Identity (`FAMILY`, `OS_NAME`) is derived by `packer-build-and-test.sh` directly
from the path it is run from: `vm-images/<cloud>/<family>/build/<os>`. There is
no registry file to update when adding a target — the path *is* the
configuration.

## Current Platforms (15 targets)

| Family | OS Target | Package Manager | Notes |
|--------|-----------|-----------------|-------|
| cloudberry | rocky9 | RPM (dnf) | Full-featured, primary |
| cloudberry | rocky10 | RPM (dnf) | Rocky Linux 10, x86_64 |
| cloudberry | rocky10-arm64 | RPM (dnf) | Rocky Linux 10, arm64 |
| cloudberry | debian13 | APT | Debian 13, x86_64 |
| cloudberry | debian13-arm64 | APT | Debian 13, arm64 |
| synxdb-cloud | al2023 | RPM (dnf) | SynxDB Cloud ops image |
| synxdb-cloud | rocky9 | RPM (dnf) | SynxDB Cloud ops image |
| synxdb-cloud | rocky10 | RPM (dnf) | SynxDB Cloud workstation image |
| synxdb-cloud | ubuntu24 | APT | SynxDB Cloud workstation image |
| partner-workstation | rocky9 | RPM (dnf) | Partner workstation. Omnistrate, kubectl, k9s, and Claude Code. No compile toolchain |
| agentic | ubuntu26 | APT | Standalone from stock Ubuntu 26.04; AI tooling |
| agentic | ubuntu26-arm64 | APT | arm64/Graviton sibling of ubuntu26; no dysk |
| agentic | ubuntu26-gpu | APT | x86_64 NVIDIA L4 image chained from the ubuntu26 `-PASSED` AMI; g6.xlarge builder |
| archlinux | arch | pacman | Cloudberry build image on official Arch x86_64. `arch-seed.sh` first |
| archlinux | arch-arm64 | pacman | Cloudberry build image on Arch Linux ARM. `arch-seed.sh` first |

Archived 2026-07-24 (recoverable from git history): al2023, centos10, debian12, ubuntu20, ubuntu22.
Retired 2026-07-27 (recoverable from git history): al2023-synxdb-elastic, rocky8.

**AI tooling is agentic-only**, except `partner-workstation` may reference `system_add_claude.sh`. Scripts such as `system_add_claude.sh`,
`system_add_ai_toolchain.sh`, `system_add_omnigent.sh`, `system_add_herdr.sh`,
`system_add_herdr_core.sh`,
and `system_add_beads.sh` must never be referenced by a `cloudberry` or
`synxdb-cloud` template — a repository policy test enforces this boundary.

## Build Harness

Run from inside a target directory:

```bash
cd vm-images/aws/<family>/build/<os>
../../../../scripts/packer-build-and-test.sh
```

AMIs are named `<family>-packer-<os>-<timestamp>`. When Goss passes, the
AMI's `Name` tag gains a `-PASSED` suffix (the name attribute never changes).
When a build fails, the harness deregisters the AMI it built and deletes its
snapshots. `--keep-failed-ami` (or `KEEP_FAILED_AMI=1`) keeps it tagged
`-FAILED` instead, and an `--existing-ami` under test is only ever tagged,
never deregistered. All builds are private-only (never publicly shared).

Before a build creates any AWS resource, `check-pinned-checksums.py` checks stored sha256 and sha512 pins in the shell provisioners this target's `main.pkr.hcl` runs, and only the CPU architecture that image builds. A literal pin may be quoted or unquoted. A trailing comment needs whitespace before the hash. Single quotes store the text as written. A stored pin whose value is not the lowercase digest of the right width fails the preflight. A mismatch stops the build. A checksum that the provisioner downloads at install time is not a stored pin and is not preflighted. `--existing-ami` skips the check.

The harness reads the account from the credentials and runs only in Synx
Engineering (`260369602265`). The account has no default VPC: builds need an
available subnet tagged `Purpose=ami-build`, which the harness passes to every
template as `subnet_id` (the first by zone name; `BUILD_AZ=us-west-2b` picks
the subnet in that zone, e.g. when an instance type has no capacity). Volumes use the account's default EBS encryption.

Builders and test instances have no public IP and no inbound rule: they run in
the private `Purpose=ami-build` subnets with the `ami-build-ssm` instance
profile and are reached only through Session Manager (Packer
`ssh_interface = "session_manager"`; the harness tunnels `ssh`/`scp` through
`AWS-StartSSHSession`). The NAT gateway exists only while the stack parameter
`NatEnabled=true`; the harness refuses to build without it. Templates must keep
the Session Manager settings and the `ami-build-builder` security group filter
(a policy test enforces it); never reintroduce a public IP, a temporary
security group, or an inbound rule.

## Adding a New Family

A new family needs no workflow edits — `validate.yml` selects targets
dynamically from the directory layout (see `.github/scripts/compute-build-matrix.sh`).

1. Create `vm-images/aws/<family>/build/<os>/` with `main.pkr.hcl`, `scripts/`, `tests/goss.yaml`.
2. Decide whether the family ships AI tooling. Only `agentic` may ship the AI toolchain. `partner-workstation` may reference `system_add_claude.sh` and no other AI script.
3. Update the Current Platforms table above and the Repository Structure/Supported Builds sections in `README.md`.
4. Build and test locally before pushing: `../../../../scripts/packer-build-and-test.sh`.

## Adding a New Target to an Existing Family

Follow this checklist to avoid common mistakes:

### 1. Directory Structure
```
vm-images/aws/<family>/build/{osname}/
├── main.pkr.hcl
├── scripts/
│   └── system_add_cbdb_build_{rpm|deb}_dependencies.sh   # (or family-appropriate OS deps script)
└── tests/
    └── goss.yaml
```

### 2. main.pkr.hcl - Required Provisioners

**⚠️ CRITICAL PROVISIONERS (in order):**
1. `system_configure_dnf.sh` (RPM-based only)
2. `system_add_cbdb_build_{rpm|deb}_dependencies.sh` (OS-specific)
3. `system_set_timezone.sh`
4. `system_add_yq.sh`
5. `system_add_awscli.sh`
6. `system_add_kernel_configs.sh`
7. `system_adduser_dbadmin.sh` (gpadmin)
8. `system_add_dbadmin_ulimits.sh` (gpadmin)
9. `system_adduser_dbadmin.sh` (cbadmin)
10. `system_add_dbadmin_ulimits.sh` (cbadmin)
11. `dbadmin_configure_environment.sh` (gpadmin)
12. `dbadmin_configure_environment.sh` (cbadmin)
13. `system_add_docker.sh`
14. `system_add_motd_manager.sh`
15. **`system_add_goss.sh`** ⚠️ **DO NOT FORGET THIS!**
16. `system_add_dbadmin_ssh_keygen.sh` — first-boot per-instance SSH keys for gpadmin/cbadmin (templates that create them)
17. **`system_prepare_image_capture.sh`** — always the last provisioner: clears build-instance SSM agent, cloud-init and machine-id state (a policy test enforces it); every source also sets `ssh_clear_authorized_keys = true`

**Common Mistake:** Creating Goss tests without including `system_add_goss.sh` provisioner. This causes "goss: command not found" errors during testing.

### 3. OS-Specific Dependencies Script

**Minimum required packages:**
- `git`, `wget`, `tmux`, `unzip`
- **`gnupg2` (RPM) or `gnupg` (DEB)** ⚠️ Required for AWS CLI GPG verification
- `htop`, `bat`, `jq` (from EPEL on RPM systems)

### 4. Goss Tests

**Required includes in tests/goss.yaml:**
```yaml
gossfile:
  ../../common/tests/common-users.yaml: {}
  ../../common/tests/common-security.yaml: {}
  ../../common/tests/common-docker.yaml: {}
```

**Must test:**
- Package installation (git, wget, tmux, unzip, htop, jq, bat)
- System services (sshd)
- Critical files (yq, aws, goss, docker, motd)
- Command execution (verify tools work)
- Default user existence

### 5. GitHub Actions Validation

**No workflow edits needed.** `validate.yml` runs unit tests and
`packer validate` for the targets `.github/scripts/compute-build-matrix.sh`
selects from the changed files:

- A change under `vm-images/aws/<family>/build/<os>/**` selects that one target.
- A change to `vm-images/common/scripts/X.sh` selects every target whose
  `main.pkr.hcl` references `X.sh` (grep-matched, not a hardcoded map).
- A change under `vm-images/scripts/**` or `vm-images/common/tests/**`
  selects every target.

No workflow builds AMIs or holds AWS credentials; a repository policy test
enforces this. Old AMIs are retired by hand.

### 6. Documentation

Update `README.md`:
- Repository structure section
- Supported Builds table

### 7. Verification Checklist

Before committing, verify:
- [ ] `system_add_goss.sh` provisioner included in main.pkr.hcl
- [ ] `system_prepare_image_capture.sh` is the last provisioner
- [ ] `subnet_id` variable and the `subnet_id`/`associate_public_ip_address` source lines copied from an existing template
- [ ] `gnupg2`/`gnupg` in dependencies script
- [ ] AMI filter and owner ID correct
- [ ] SSH username matches AMI default user
- [ ] All scripts executable (`chmod +x`)
- [ ] README.md updated (Repository Structure + Supported Builds table)
- [ ] Stored checksum preflight passes: `../../../../scripts/check-pinned-checksums.py main.pkr.hcl`
- [ ] Local build test passes: `packer validate` and `../../../../scripts/packer-build-and-test.sh`

## Platform-Specific Notes

### RPM-based Systems (CentOS, Rocky, Amazon Linux)
- Use `dnf` package manager
- Include `system_configure_dnf.sh` provisioner
- Install from EPEL: `--enablerepo=epel`
- May need SELinux configuration
- Default user varies: `ec2-user` (AL2023), `rocky` (Rocky), `centos` (CentOS)

### DEB-based Systems (Ubuntu, Debian)
- Use `apt` package manager
- Include locale configuration script
- May need `system_set_default_locale.sh`
- Default user: `ubuntu` (Ubuntu), `admin` (Debian)

### Arch Linux
- No publisher AMI. `vm-images/scripts/arch-seed.sh` registers a private UEFI seed, then Packer uses `owners = ["self"]`.
- The amazon-ebs builder has no boot mode argument. CreateImage keeps the boot mode of the instance launched from that seed.
- x86_64 is official Arch. aarch64 is Arch Linux ARM (`ID=archarm`), because Arch has no official aarch64 port.
- Default user: `arch`. The harness SSH user for `arch` and `arch-arm64` is `arch`.
- Package manager: `pacman`. The image installs the Cloudberry compile toolchain, Java 21, pinned Maven, Go, Rust, Xerces-C, gpadmin, cbadmin, and Docker. Docker is the extra package `docker`, not `docker-ce`. `arch` and `archarm` are handled in `system_add_gh.sh`, `system_add_glow.sh`, `system_add_docker.sh`, and `system_add_swap.sh`. `system_config_java21_home.sh` calls `alternatives` only when that binary exists: Arch installs `/usr/lib/jvm/java-21-openjdk/bin/java` and has no `alternatives`.
- While the guest runs, `arch-seed.sh` prints `Guest <status> poll <n>` and, every few polls, the tail of the helper's `/tmp/arch-seed.log`. A failed guest prints that log, then `Error: guest command <status>`, before the helper is terminated.
- `pacman -Qlq` does not list `modules.dep`. depmod writes that file. The arm64 provisioner reads the kernel release from a package-owned path under the module directory and still checks `ena` with `modinfo -k`.
- `pacman -Q` proves a build package is gone only when stderr is exactly the C-locale bytes `error: package '<name>' was not found` and the newline that ends that line. Any other byte fails the seed.
- The serial console is its own options-line field `console=ttyS0,115200n8`. Kernel fields split on space, tab, newline, vertical tab, form feed, carriage return, and the 0xA0 byte outside quotes, and a double-quoted value is one field. Quotes inside a parameter name stay in that name. A quote that wraps a value is not part of the value. A matching double quote that wraps the whole options value is loader syntax: systemd-boot removes it before Linux sees the fields, and an inserted console stays inside that quote. A matching single quote is loader syntax only for systemd-boot 260 and newer, as reported by bootctl. An older or unknown loader keeps those single quotes, and the inserted console is placed outside them. A CR is a line boundary, including a bare CR between two directives. A loader options directive is a line that, after trimming spaces and tabs, has the key options separated from a non-empty value by a space or tab. A vertical tab does not separate that key, and a line that is only options is not a directive. One or more spaces or tabs may separate options from its value. A backslash is a literal character. A field that is -- ends the kernel command line, and fields after it belong to init. A leading indent still counts as an options line. Text elsewhere in the loader entry does not satisfy the check. A failed read, including the temporary copy, is not parsed and does not replace the entry. An entry that contains a NUL byte is rejected and not edited. An entry whose UTF-8 sequences systemd-boot would drop on the way to UCS-2 is rejected and not edited. A lone 0xA0 byte is dropped. The two-byte nonbreaking space C2 A0 is kept, and the surviving 0xA0 byte still splits a kernel field. Each edit is written to its own sibling. That sibling is classified before it replaces the live entry. A failed read or a rejected replacement removes the sibling and leaves the live file unchanged.

## Common Errors and Solutions

### "goss: command not found"
**Cause:** Missing `system_add_goss.sh` provisioner in main.pkr.hcl
**Solution:** Add the provisioner near the end; the tail order is `system_add_goss.sh` → `system_add_dbadmin_ssh_keygen.sh` (templates that create gpadmin/cbadmin) → `system_prepare_image_capture.sh`

### "gpg: command not found"
**Cause:** Missing `gnupg2` or `gnupg` package
**Solution:** Add to OS-specific dependencies script

### Build failed and the AMI was discarded
**Cause:** Goss tests failed or couldn't run; the harness deregistered the AMI and deleted its snapshots
**Solution:** Check the `goss-test-results-*.xml` and the Packer log; verify all tested packages/tools are installed. Rerun with `--keep-failed-ami` if the image itself must be launched for inspection (it is then tagged `-FAILED`)

### Pinned checksum mismatch
**Cause:** A stored `NAME_SHA256` or `NAME_SHA512` in a provisioner this target runs does not match the file at its URL. `tony/tmux-config` `master` is one of these pins.
**Solution:** `check-pinned-checksums.py` prints the computed digest before any AWS call. Update that pin, or point the URL at a fixed commit. A checksum the provisioner downloads at install time is not preflighted.

### "the build VPC has no NAT gateway"
**Cause:** The `ami-build-network` stack is deployed with `NatEnabled=false` (the default between build periods)
**Solution:** Update the stack with `NatEnabled=true`, build, then update it back to `false`

### "no available Purpose=ami-build subnet"
**Cause:** The build VPC stack (`infra/engineering-ami-build.cfn.yaml`) is not deployed, or the credentials are not for Synx Engineering
**Solution:** Check `AWS_PROFILE=synx-engineering`; confirm the subnets exist with `aws ec2 describe-subnets --filters Name=tag:Purpose,Values=ami-build`

### Validation does not run for a script/target change
**Cause:** Rare — targets are selected dynamically from the directory layout and HCL references, not a hardcoded map.
**Solution:** Check `.github/scripts/compute-build-matrix.sh`; verify the changed script's basename appears in the target's `main.pkr.hcl`.

## Important Patterns

1. **Two database admin users:** Always create both `gpadmin` and `cbadmin` with identical configurations
2. **User environment configuration:** Must run `dbadmin_configure_environment.sh` for both users
3. **Test framework near the end:** `system_add_goss.sh` goes after all tools are installed; only `system_add_dbadmin_ssh_keygen.sh` (where gpadmin/cbadmin exist) and then `system_prepare_image_capture.sh` run after it
4. **Goss tests match reality:** Only test packages/tools that are actually installed by provisioners
5. **No baked SSH keys:** the image ships no SSH key pair for any user (a policy test and goss enforce it). `gpadmin`/`cbadmin` get a per-instance Ed25519 key at first boot from `cloudberry-dbadmin-ssh-keygen.service` (`system_add_dbadmin_ssh_keygen.sh`), which writes `/var/lib/cloudberry/dbadmin-ssh-keys.ready` and leaves `authorized_keys` empty. Multi-node clusters trust each other after the launcher's `lkeyx` exchanges the public keys. A template built from our own image (`owners = ["self"]`, including ubuntu26-gpu and both archlinux targets) must create that marker in `user_data` `bootcmd`, so the unit never generates keys on the builder (deleted key bytes could survive in the snapshot); a test enforces it. The archlinux seed already runs the SSM agent, so those templates set no `user_data_file` and no `pause_before_ssm`.

## Build Process Flow

```
Packer Build → Provisioners Execute → AMI Created → Test Instance Launched
→ Goss Tests Run → Test Instance Terminated → PASSED: tag Name | FAILED: deregister AMI + delete snapshots
```

## Key Files

- `vm-images/common/scripts/` - Shared provisioners (61 scripts)
- `vm-images/scripts/packer-build-and-test.sh` - Main build orchestrator
- `vm-images/scripts/check-pinned-checksums.py` - Stored checksum preflight for the target being built
- `.github/scripts/compute-build-matrix.sh` - Selects targets for `validate.yml`
- `.github/workflows/validate.yml` - Offline checks (unit tests, packer validate)
- `infra/engineering-ami-build.cfn.yaml` - Build VPC in Synx Engineering
- Each target's `main.pkr.hcl` - Build definition
- Each target's `tests/goss.yaml` - Validation tests

## Development Workflow

1. Make changes to scripts or configurations on a branch
2. Build and test locally: `AWS_PROFILE=synx-engineering ../../../../scripts/packer-build-and-test.sh`
3. Passing AMIs tagged `-PASSED`; failed builds deregistered and their snapshots deleted
4. Open a PR; `validate.yml` runs unit tests and `packer validate`
5. Retire old AMIs by hand

## Critical Success Factors

- **Dependencies first:** Install all tools before testing them
- **Test what you install:** Goss tests should match provisioners
- **Consistency:** Follow patterns from existing platforms
- **Validation:** Always test locally before pushing
