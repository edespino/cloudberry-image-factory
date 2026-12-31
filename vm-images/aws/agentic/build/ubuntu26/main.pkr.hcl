packer {
  required_plugins {
    amazon = {
      version = ">= 1.2.6"
      source  = "github.com/hashicorp/amazon"
    }
  }
}

variable "family" {
  type = string
}

variable "os_name" {
  type    = string
}

variable "default_username" {
  type    = string
  default = "ubuntu"
}

variable "custom_shell_commands" {
  type    = list(string)
  default = []
}

variable "region" {
  type    = string
  default = ""
}

# The Purpose=ami-build subnet, passed by packer-build-and-test.sh with -var so
# no environment or .pkrvars.hcl value can override it. The build account has
# no default VPC; the empty default only serves packer validate. Credentials
# come only from the AWS SDK chain the harness checks (no credential variables).
variable "subnet_id" {
  type    = string
  default = ""
}

source "amazon-ebs" "base-build-image" {
  region        = var.region
  # Session Manager access only: the builder gets no public IP and no inbound
  # rule. It runs in the private Purpose=ami-build subnet with the stack's
  # ami-build-ssm instance profile and no-inbound ami-build-builder security
  # group (infra/engineering-ami-build.cfn.yaml).
  subnet_id                   = var.subnet_id
  associate_public_ip_address = false
  ssh_interface               = "session_manager"
  iam_instance_profile        = "ami-build-ssm"
  pause_before_ssm            = "30s"
  security_group_filter {
    filters = {
      "group-name" = "ami-build-builder"
    }
  }

  # The account's SCP denies RunInstances unless IMDSv2 is required
  # (RequireImdsv2OnLaunch); Packer's default request sends HttpTokens=optional.
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  instance_type = "t3.2xlarge"

  source_ami_filter {
    filters = {
      name                = "*ubuntu-resolute-26.04-amd64-minimal-*"
      virtualization-type = "hvm"
    }
    owners      = ["099720109477"]
    most_recent = true
  }

  ssh_username         = "ubuntu"
  # Remove Packer's temporary public key from authorized_keys before capture.
  ssh_clear_authorized_keys = true

  # Omit ami_description: it would call denied ModifyImageAttribute.
  ami_name = format("%s-packer-%s-%s", var.family, var.os_name, formatdate("YYYYMMDD-HHmmss", timestamp()))

  # 32 GiB: the 8 GiB swap file plus the agentic toolchain and Rust fills 24.
  launch_block_device_mappings {
    device_name           = "/dev/sda1"
    volume_size           = 32
    volume_type           = "gp2"
    delete_on_termination = true
  }
}

build {
  sources = ["source.amazon-ebs.base-build-image"]

  # NOTE: system_configure_dnf.sh is RPM-only and intentionally omitted.
  # NOTE: The Rocky 10 kernel-modules-extra upgrade + reboot is also omitted:
  # Ubuntu AWS kernels ship xt_addrtype/br_netfilter in the default
  # linux-modules-*-aws package, so Docker needs no kernel work here.

  provisioner "shell" {
    script = "scripts/system_add_synxdb_cloud_dependencies.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_config_java21_home.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_maven.sh"
  }

  # Configure en_US.UTF-8 system locale (DEB platforms only)
  provisioner "shell" {
    script = "scripts/system_set_default_locale.sh"
  }

  # NOTE: The rocky10-synxdb-cloud "upgrade system pip" step (ensurepip) is
  # omitted: ensurepip is disabled on Debian/Ubuntu and the system Python is
  # PEP 668 externally managed. python3-pip/python3-venv come from apt via
  # system_add_synxdb_cloud_dependencies.sh; venvs upgrade their own pip below.

  # Install Python dependencies in venv (omnistrate-cli-tools + synxdb-cli)
  provisioner "shell" {
    inline = [
      "python3 -m venv /home/ubuntu/.venv",
      "/home/ubuntu/.venv/bin/pip install --upgrade pip",
      "/home/ubuntu/.venv/bin/pip install 'rich>=13.0.0' 'click>=8.0.0' 'pyyaml>=6.0.0' 'pydantic>=2.0.0' 'pydantic-settings>=2.0.0' 'boto3>=1.28.0' 'readchar>=4.0.0' 'typer>=0.9.0' 'httpx>=0.25.0' check-jsonschema"
    ]
  }

  # Create gpadmin user first
  provisioner "shell" {
    script = "../../../../common/scripts/system_adduser_dbadmin.sh"
    environment_vars = [
      "DB_USERNAME=gpadmin"
    ]
  }

  # Create cbadmin user second
  provisioner "shell" {
    script = "../../../../common/scripts/system_adduser_dbadmin.sh"
    environment_vars = [
      "DB_USERNAME=cbadmin"
    ]
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_yq.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_awscli.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_azure_cli.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_gcloud_cli.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_set_timezone.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_config_starship_prompt.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_swap.sh"
  }

  # Configure gpadmin environment
  provisioner "shell" {
    script = "../../../../common/scripts/dbadmin_configure_environment.sh"
    environment_vars = [
      "DB_USERNAME=gpadmin"
    ]
  }

  # Configure cbadmin environment
  provisioner "shell" {
    script = "../../../../common/scripts/dbadmin_configure_environment.sh"
    environment_vars = [
      "DB_USERNAME=cbadmin"
    ]
  }

  # Configure ubuntu environment
  provisioner "shell" {
    script = "../../../../common/scripts/dbadmin_configure_environment.sh"
    environment_vars = [
      "DB_USERNAME=ubuntu"
    ]
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_gh.sh"
  }

  # Install glow (terminal markdown viewer, Charm repo)
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_glow.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_helm_kubectl.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_omnistrate_ctl.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_k9s.sh"
  }

  # Install kind (Kubernetes IN Docker)
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_kind.sh"
  }

  # Install Terraform
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_terraform.sh"
  }

  # Install OpenTofu
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_tofu.sh"
  }

  # Install Packer (HashiCorp APT repo)
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_packer.sh"
  }

  # Install age (file encryption)
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_age.sh"
  }

  # Install sops (secrets management)
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_sops.sh"
  }

  # Install ansible-core + community.sops collection
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_ansible.sh"
  }

  # Install uv (required by omnigent)
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_uv.sh"
  }

  # Install Node.js 22 LTS (required by omnigent's claude/codex/pi harnesses)
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_nodejs.sh"
  }

  # Install the AI agent toolchain for ubuntu (single consolidated process:
  # claude, pi, codex, copilot, gemini, cursor-agent, kimi, opencode, hermes,
  # agy, grok — all per-user so each tool can self-update)
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_ai_toolchain.sh"
    environment_vars = [
      "DB_USERNAME=ubuntu"
    ]
  }

  # Install Omnigent for ubuntu
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_omnigent.sh"
    environment_vars = [
      "DB_USERNAME=ubuntu"
    ]
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_1password_cli.sh"
  }

  # OpenVPN, GitLab glab 1.141.0, and vpnctl.
  # glab's deb name is chosen from dpkg architecture inside system_add_glab.sh.
  # Vault pointer, account file, and GitLab host key are host files, not part of this image.
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_openvpn.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_glab.sh"
  }

  provisioner "file" {
    source      = "../../../../common/scripts/vpnctl"
    destination = "/tmp/vpnctl"
  }

  provisioner "file" {
    source      = "../../../../common/scripts/vpnctl-inner.sh"
    destination = "/tmp/vpnctl-inner.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_vpnctl.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_direnv.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_motd_manager.sh"
    environment_vars = [
      "MOTD_TEMPLATE=synx"
    ]
  }

  # Install Claude CLI for gpadmin
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_claude.sh"
    environment_vars = [
      "DB_USERNAME=gpadmin"
    ]
  }

  # Install Claude CLI for cbadmin
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_claude.sh"
    environment_vars = [
      "DB_USERNAME=cbadmin"
    ]
  }

  # NOTE: claude for ubuntu comes from system_add_ai_toolchain.sh above;
  # gpadmin/cbadmin keep the standalone claude install.

  # Install gitleaks + auto-enable pre-commit hook via init.templatedir
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_gitleaks.sh"
  }

  # NOTE: opencode for ubuntu comes from system_add_ai_toolchain.sh above.

  # Install Cloudsmith CLI via uv tool (isolated venv; works under access-env PYTHONNOUSERSITE=1)
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_cloudsmith_cli.sh"
  }

  # Install autoenv for .env file support (system-wide)
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_autoenv.sh"
  }

  # Install git-profile selector command
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_git_profiles.sh"
  }

  # Install zellij terminal multiplexer
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_zellij.sh"
  }

  # Install herdr-core (hc) system-wide
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_herdr_core.sh"
  }

  # Install hwatch (modern watch alternative)
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_hwatch.sh"
  }

  # Install dysk (better df alternative)
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_dysk.sh"
  }

  # Install zoxide (smarter cd command)
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_zoxide.sh"
  }

  # Install Go
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_golang.sh"
  }

  # Rust 1.101.0 through rustup. Components: rustc, cargo, rustfmt, clippy.
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_rust.sh"
  }

  # Install Dolt
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_dolt.sh"
  }

  # Install beads/bd
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_beads.sh"
  }

  # Install Bun JavaScript runtime
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_bun.sh"
  }

  # Configure SSH agent forwarding persistence for tmux
  provisioner "shell" {
    script = "../../../../common/scripts/system_configure_ssh_agent_tmux.sh"
  }

  # Configure Claude Code settings for gpadmin
  provisioner "shell" {
    script = "../../../../common/scripts/system_configure_claude.sh"
    environment_vars = [
      "DB_USERNAME=gpadmin"
    ]
  }

  # Configure Claude Code settings for cbadmin
  provisioner "shell" {
    script = "../../../../common/scripts/system_configure_claude.sh"
    environment_vars = [
      "DB_USERNAME=cbadmin"
    ]
  }

  # Configure Claude Code settings for ubuntu
  provisioner "shell" {
    script = "../../../../common/scripts/system_configure_claude.sh"
    environment_vars = [
      "DB_USERNAME=ubuntu"
    ]
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_goss.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_docker.sh"
  }

  # Per-instance gpadmin/cbadmin SSH keys, generated at first boot.
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_dbadmin_ssh_keygen.sh"
  }

  # Last provisioner: clear build-instance SSM agent and cloud-init state
  # before the image is captured.
  provisioner "shell" {
    script = "../../../../common/scripts/system_prepare_image_capture.sh"
  }

  post-processors {
    post-processor "manifest" {
      output = "packer-manifest.json"
    }
  }
}
