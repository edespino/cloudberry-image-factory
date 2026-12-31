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
  default = "arch"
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

  instance_type = "t4g.2xlarge"

  # No official Arch Linux AMI, and no official aarch64 port. arch-seed.sh
  # registers a private UEFI seed from the Arch Linux ARM generic tarball
  # and this target launches that. amazon-ebs has no boot mode argument;
  # CreateImage keeps the boot mode of the instance. The seed already runs
  # amazon-ssm-agent, so this template does not install it.
  # The base image's cloudberry-dbadmin-ssh-keygen.service runs only while
  # its marker is absent. Creating the marker at every boot of this builder
  # (bootcmd runs before the unit) keeps it from generating gpadmin/cbadmin
  # keys here, where deleted key bytes could survive in the snapshot.
  # system_prepare_image_capture.sh removes the marker, so instances launched
  # from this image generate their own keys.
  user_data = <<-EOT
    #cloud-config
    bootcmd:
      - [sh, -c, "install -d -m 0755 /var/lib/cloudberry && touch /var/lib/cloudberry/dbadmin-ssh-keys.ready"]
  EOT
  source_ami_filter {
    filters = {
      name                = "archlinux-seed-aarch64-*"
      virtualization-type = "hvm"
    }
    owners      = ["self"]
    most_recent = true
  }

  ssh_username = "arch"
  # Packer stops after a few authentication failures. Those are not covered
  # by ssh_timeout. Keep trying while cloud-init installs the EC2 key.
  ssh_handshake_attempts = 90
  # Remove Packer's temporary public key from authorized_keys before capture.
  ssh_clear_authorized_keys = true

  # Omit ami_description: it would call denied ModifyImageAttribute.
  ami_name = format("%s-packer-%s-%s", var.family, var.os_name, formatdate("YYYYMMDD-HHmmss", timestamp()))

  launch_block_device_mappings {
    device_name           = "/dev/xvda"
    volume_size           = 24
    volume_type           = "gp3"
    delete_on_termination = true
  }
}

build {
  sources = ["source.amazon-ebs.base-build-image"]

  provisioner "shell" {
    script = "scripts/system_arch_pacman.sh"
  }

  # pacman -Syu may replace the running kernel's modules. Docker's modprobe
  # has to see the kernel this image boots. RPM-only dnf and SELinux steps
  # are omitted.
  provisioner "shell" {
    inline            = ["sudo reboot"]
    expect_disconnect = true
  }

  provisioner "shell" {
    pause_before = "30s"
    inline = [
      "echo 'Back online after kernel upgrade, running kernel:'",
      "uname -r"
    ]
  }

  provisioner "shell" {
    script = "scripts/system_add_cbdb_build_pacman_dependencies.sh"
  }

  provisioner "shell" {
    script = "scripts/system_set_default_locale.sh"
  }

  # OpenJDK 21. Do not use system_config_java_home.sh: it requires Java 8.
  provisioner "shell" {
    script = "../../../../common/scripts/system_config_java21_home.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_maven.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_golang.sh"
  }

  # Latest Node.js 26. A new major is a separate change.
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_nodejs.sh"
  }

  # Rust 1.101.0 through rustup. Components: rustc, cargo, rustfmt, clippy.
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_rust.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_cbdb_xerces_c_build_dependency.sh"
  }

  # Create gpadmin user first
  provisioner "shell" {
    script = "../../../../common/scripts/system_adduser_dbadmin.sh"
    environment_vars = [
      "DB_USERNAME=gpadmin"
    ]
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_dbadmin_ulimits.sh"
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
    script = "../../../../common/scripts/system_add_dbadmin_ulimits.sh"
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
    script = "../../../../common/scripts/system_set_timezone.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_config_starship_prompt.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_kernel_configs.sh"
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

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_motd_manager.sh"
  }

  provisioner "shell" {
    script = "../../../../common/scripts/system_add_gh.sh"
  }

  # Install glow (terminal markdown viewer)
  provisioner "shell" {
    script = "../../../../common/scripts/system_add_glow.sh"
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
