#!/bin/bash
#
# Register a private Arch seed AMI (x86_64 or aarch64) in the Engineering
# build VPC. The helper is Amazon Linux 2023 and is terminated on the way
# out. The scratch volume is deleted. The snapshot is deleted only when
# register-image did not succeed. This script never calls deregister-image.
#
# NAT must already be on. This script does not change ami-build-network.
#
set -euo pipefail

REGION="us-west-2"
ENGINEERING_ACCOUNT="260369602265"
# Public Amazon Linux 2023 owner, the same publisher as the al2023 target.
AMAZON_LINUX_OWNER="137112412989"
BUILD_INSTANCE_PROFILE="ami-build-ssm"
GUEST="$(cd "$(dirname "$0")" && pwd)/arch-seed-guest.sh"

INSTANCE_ID=""
VOLUME_ID=""
SNAPSHOT_ID=""
KEEP_SNAPSHOT=0

usage() {
  echo "Usage: arch-seed.sh x86_64|aarch64" >&2
}

cleanup() {
  local status=$?
  set +e
  trap - EXIT
  if [ -n "${SNAPSHOT_ID}" ] && [ "${KEEP_SNAPSHOT}" != "1" ]; then
    echo "Deleting snapshot ${SNAPSHOT_ID} because register-image did not succeed" >&2
    aws ec2 delete-snapshot --snapshot-id "${SNAPSHOT_ID}" --region "${REGION}" || true
  fi
  if [ -n "${INSTANCE_ID}" ]; then
    aws ec2 terminate-instances --instance-ids "${INSTANCE_ID}" --region "${REGION}" >/dev/null || true
  fi
  if [ -n "${VOLUME_ID}" ]; then
    i=0
    while [ "${i}" -lt 12 ]; do
      if aws ec2 delete-volume --volume-id "${VOLUME_ID}" --region "${REGION}"; then
        break
      fi
      i=$((i + 1))
      sleep "${SEED_POLL_SECONDS:-10}"
    done
  fi
  exit "${status}"
}
trap cleanup EXIT

aws_text() {
  aws "$@" --output text --region "${REGION}"
}

# The guest appends the real failure to /tmp/arch-seed.log and redirects
# pacstrap there. SSM's own streams do not carry that file. Read it while
# the helper is still up. lines is a small integer (80 or 400).
# GetCommandInvocation returns only the first 24000 characters of stdout.
# After the line tail, keep the last 20000 bytes so the final error stays.
read_guest_log() {
  local lines="$1"
  local params id invocation status text i
  params=$(mktemp)
  python3 - "${params}" "${lines}" <<'PY'
import json, pathlib, sys
dest, lines = sys.argv[1:]
command = (
    "tail -n %d /tmp/arch-seed.log 2>/dev/null | tail -c 20000 || true"
    % int(lines)
)
pathlib.Path(dest).write_text(json.dumps({"commands": [command]}))
PY
  id=$(aws_text ssm send-command \
    --instance-ids "${INSTANCE_ID}" \
    --document-name "AWS-RunShellScript" \
    --comment "arch-seed-guest-log" \
    --parameters "file://${params}" \
    --query "Command.CommandId") || { rm -f "${params}"; return 0; }
  rm -f "${params}"
  i=0
  while [ "${i}" -lt 10 ]; do
    invocation=$(aws ssm get-command-invocation \
      --command-id "${id}" \
      --instance-id "${INSTANCE_ID}" \
      --output json \
      --region "${REGION}" 2>/dev/null || true)
    if [ -n "${invocation}" ]; then
      status=$(printf '%s' "${invocation}" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("Status",""))')
      case "${status}" in
        Success|Failed|Cancelled|TimedOut|Cancelling)
          text=$(printf '%s' "${invocation}" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("StandardOutputContent",""), end="")')
          printf '%s' "${text}"
          return 0
          ;;
      esac
    fi
    i=$((i + 1))
    sleep 1
  done
  return 0
}

show_guest_log() {
  local lines="$1"
  local announce_empty="$2"
  local text
  text=$(read_guest_log "${lines}" || true)
  if [ -z "${text}" ]; then
    if [ "${announce_empty}" = "yes" ]; then
      echo "Guest log was empty." >&2
    fi
    return 0
  fi
  printf '%s\n' "--- guest log ---" >&2
  printf '%s\n' "${text}" >&2
  printf '%s\n' "--- guest log end ---" >&2
}

# SSM stdout and stderr are not the guest log. A failure that never
# reaches the log file is visible only here.
print_invocation_streams() {
  local text
  if [ -z "${invocation:-}" ]; then
    return 0
  fi
  text=$(printf '%s' "${invocation}" | python3 -c 'import json,sys
try:
    doc=json.load(sys.stdin)
except Exception:
    sys.exit(0)
chunks=[]
for label in ("stderr","stdout"):
    key="StandardErrorContent" if label=="stderr" else "StandardOutputContent"
    body=doc.get(key) or ""
    if not body:
        continue
    chunks.append("--- guest %s ---" % label)
    chunks.append(body if body.endswith("\n") else body+"\n")
    chunks.append("--- guest %s end ---" % label)
sys.stdout.write("".join(line if line.endswith("\n") else line+"\n" for line in chunks))
') || true
  if [ -n "${text}" ]; then
    printf '%s\n' "${text}" >&2
  fi
}

finish_guest_failure() {
  local label="$1"
  local where="$2"
  echo "Guest ${label} ${where}" >&2
  print_invocation_streams
  show_guest_log 400 yes
  echo "Error: guest command ${label}" >&2
  exit 1
}

if [ "$#" -ne 1 ]; then
  usage
  exit 2
fi

ARCH=$1
case "${ARCH}" in
  x86_64)
    HELPER_NAME_FILTER="al2023-ami-2023.*-kernel-6.1-x86_64"
    INSTANCE_TYPE="t3.large"
    AWS_ARCH="x86_64"
    ;;
  aarch64)
    HELPER_NAME_FILTER="al2023-ami-2023.*-kernel-6.1-arm64"
    INSTANCE_TYPE="t4g.large"
    AWS_ARCH="arm64"
    ;;
  *)
    usage
    exit 2
    ;;
esac

BUILD_AZ="${BUILD_AZ:-}"
if [ -n "${BUILD_AZ}" ] && ! printf '%s\n' "${BUILD_AZ}" | grep -Eq "^${REGION}[a-z]$"; then
  echo "Error: BUILD_AZ must be an Availability Zone in ${REGION} (got '${BUILD_AZ}')." >&2
  exit 2
fi

account=$(aws_text sts get-caller-identity --query "Account")
if [ "${account}" != "${ENGINEERING_ACCOUNT}" ]; then
  echo "Error: credentials belong to account '${account}', not the build account ${ENGINEERING_ACCOUNT}." >&2
  exit 1
fi

zone_filters="Name=tag:Purpose,Values=ami-build Name=state,Values=available"
if [ -n "${BUILD_AZ}" ]; then
  zone_filters="${zone_filters} Name=availability-zone,Values=${BUILD_AZ}"
fi
# shellcheck disable=SC2086
network=$(aws_text ec2 describe-subnets --filters ${zone_filters} \
  --query "sort_by(Subnets, &AvailabilityZone)[0].[SubnetId,VpcId,AvailabilityZone]")
SUBNET_ID=$(printf '%s\n' "${network}" | awk '{ print $1 }')
VPC_ID=$(printf '%s\n' "${network}" | awk '{ print $2 }')
AZ=$(printf '%s\n' "${network}" | awk '{ print $3 }')
if ! printf '%s\n' "${SUBNET_ID}" | grep -Eq '^subnet-[0-9a-f]+$' \
  || ! printf '%s\n' "${VPC_ID}" | grep -Eq '^vpc-[0-9a-f]+$'; then
  echo "Error: no available Purpose=ami-build subnet in ${ENGINEERING_ACCOUNT}${BUILD_AZ:+ in ${BUILD_AZ}}." >&2
  exit 1
fi

nats=$(aws_text ec2 describe-nat-gateways \
  --filter "Name=vpc-id,Values=${VPC_ID}" "Name=state,Values=available" \
  --query "length(NatGateways)")
if [ "${nats}" = "0" ] || [ -z "${nats}" ] || [ "${nats}" = "None" ]; then
  echo "Error: the build VPC has no NAT gateway; update the ami-build-network stack with NatEnabled=true before building." >&2
  exit 1
fi

if ! aws iam get-instance-profile --instance-profile-name "${BUILD_INSTANCE_PROFILE}" \
  --query "InstanceProfile.InstanceProfileName" --output text >/dev/null; then
  echo "Error: instance profile ${BUILD_INSTANCE_PROFILE} not found; deploy the ami-build-network stack." >&2
  exit 1
fi

SG_ID=$(aws_text ec2 describe-security-groups \
  --filters "Name=group-name,Values=ami-build-builder" "Name=vpc-id,Values=${VPC_ID}" \
  --query "SecurityGroups[0].GroupId")
if ! printf '%s\n' "${SG_ID}" | grep -Eq '^sg-[0-9a-f]+$'; then
  echo "Error: ami-build-builder security group not found in ${VPC_ID}." >&2
  exit 1
fi

HELPER_AMI=$(aws_text ec2 describe-images \
  --owners "${AMAZON_LINUX_OWNER}" \
  --filters "Name=name,Values=${HELPER_NAME_FILTER}" "Name=virtualization-type,Values=hvm" \
  --query "sort_by(Images, &CreationDate)[-1].ImageId")
if ! printf '%s\n' "${HELPER_AMI}" | grep -Eq '^ami-[0-9a-f]+$'; then
  echo "Error: no helper AMI matched ${HELPER_NAME_FILTER}." >&2
  exit 1
fi

TS="${SEED_TIMESTAMP:-$(date -u +%Y%m%d-%H%M%S)}"
HELPER_NAME="archlinux-seed-helper-${ARCH}-${TS}"
SEED_NAME="archlinux-seed-${ARCH}-${TS}"

INSTANCE_ID=$(aws_text ec2 run-instances \
  --image-id "${HELPER_AMI}" \
  --instance-type "${INSTANCE_TYPE}" \
  --subnet-id "${SUBNET_ID}" \
  --security-group-ids "${SG_ID}" \
  --iam-instance-profile "Name=${BUILD_INSTANCE_PROFILE}" \
  --no-associate-public-ip-address \
  --metadata-options "HttpTokens=required,HttpEndpoint=enabled,HttpPutResponseHopLimit=1" \
  --count 1 \
  --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=${HELPER_NAME}}]" \
  --query "Instances[0].InstanceId")
echo "Helper ${INSTANCE_ID} (${INSTANCE_TYPE})"

i=0
while [ "${i}" -lt "${SEED_POLL_TRIES:-60}" ]; do
  state=$(aws_text ec2 describe-instances --instance-ids "${INSTANCE_ID}" \
    --query "Reservations[0].Instances[0].State.Name")
  [ "${state}" = "running" ] && break
  i=$((i + 1))
  sleep "${SEED_POLL_SECONDS:-10}"
done
[ "${state}" = "running" ]

VOLUME_ID=$(aws_text ec2 create-volume \
  --availability-zone "${AZ}" \
  --size 8 \
  --volume-type gp3 \
  --encrypted \
  --tag-specifications "ResourceType=volume,Tags=[{Key=Name,Value=archlinux-seed-disk-${ARCH}-${TS}}]" \
  --query "VolumeId")
echo "Volume ${VOLUME_ID}"

i=0
while [ "${i}" -lt "${SEED_POLL_TRIES:-60}" ]; do
  vol_state=$(aws_text ec2 describe-volumes --volume-ids "${VOLUME_ID}" --query "Volumes[0].State")
  [ "${vol_state}" = "available" ] && break
  i=$((i + 1))
  sleep "${SEED_POLL_SECONDS:-10}"
done
[ "${vol_state}" = "available" ]

aws ec2 attach-volume --volume-id "${VOLUME_ID}" --instance-id "${INSTANCE_ID}" --device /dev/sdf --region "${REGION}" >/dev/null

i=0
while [ "${i}" -lt "${SEED_POLL_TRIES:-60}" ]; do
  attach_state=$(aws_text ec2 describe-volumes --volume-ids "${VOLUME_ID}" \
    --query "Volumes[0].Attachments[0].State")
  [ "${attach_state}" = "attached" ] && break
  i=$((i + 1))
  sleep "${SEED_POLL_SECONDS:-10}"
done
[ "${attach_state}" = "attached" ]

i=0
while [ "${i}" -lt "${SEED_POLL_TRIES:-60}" ]; do
  ping=$(aws_text ssm describe-instance-information \
    --filters "Key=InstanceIds,Values=${INSTANCE_ID}" \
    --query "InstanceInformationList[0].PingStatus")
  [ "${ping}" = "Online" ] && break
  i=$((i + 1))
  sleep "${SEED_POLL_SECONDS:-10}"
done
[ "${ping}" = "Online" ]

params=$(mktemp)
python3 - "${GUEST}" "${VOLUME_ID}" "${ARCH}" "${params}" <<'PY'
import base64, gzip, json, pathlib, sys
guest, volume, arch, dest = sys.argv[1:]
payload = base64.b64encode(gzip.compress(pathlib.Path(guest).read_bytes())).decode("ascii")
command = (
    "export SEED_VOLUME_ID='%s'\n"
    "export SEED_ARCH='%s'\n"
    "printf '%%s' '%s' | base64 -d | gzip -d | bash\n"
) % (volume, arch, payload)
pathlib.Path(dest).write_text(json.dumps({"commands": [command]}))
PY

COMMAND_ID=$(aws_text ssm send-command \
  --instance-ids "${INSTANCE_ID}" \
  --document-name "AWS-RunShellScript" \
  --comment "arch-seed-guest" \
  --parameters "file://${params}" \
  --query "Command.CommandId")
rm -f "${params}"
echo "Guest command ${COMMAND_ID}"

guest_status=""
stdout=""
invocation=""
i=0
while [ "${i}" -lt "${SEED_GUEST_POLLS:-120}" ]; do
  invocation=$(aws ssm get-command-invocation \
    --command-id "${COMMAND_ID}" \
    --instance-id "${INSTANCE_ID}" \
    --output json \
    --region "${REGION}" 2>/dev/null || true)
  if [ -n "${invocation}" ]; then
    guest_status=$(printf '%s' "${invocation}" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("Status",""))')
    case "${guest_status}" in
      Success)
        stdout=$(printf '%s' "${invocation}" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("StandardOutputContent",""), end="")')
        echo "Guest Success poll ${i}"
        break
        ;;
      Failed|Cancelled|TimedOut|Cancelling)
        finish_guest_failure "${guest_status}" "poll ${i}"
        ;;
      InProgress|Pending|Delayed)
        echo "Guest ${guest_status} poll ${i}"
        every=${SEED_LOG_EVERY:-4}
        if [ "${every}" != "0" ] && [ $((i % every)) -eq 0 ]; then
          show_guest_log 80 no
        fi
        ;;
    esac
  else
    echo "Guest poll ${i} returned no invocation" >&2
  fi
  i=$((i + 1))
  sleep "${SEED_POLL_SECONDS:-15}"
done
if [ "${guest_status}" != "Success" ]; then
  finish_guest_failure "timed out" "poll limit ${SEED_GUEST_POLLS:-120}"
fi

BOOTSTRAP_NAME=$(printf '%s\n' "${stdout}" | awk -F= '/^BOOTSTRAP_NAME=/ { value=$2 } END { print value }')
if ! printf '%s\n' "${BOOTSTRAP_NAME}" | grep -Eq '^[A-Za-z0-9._@+-]+$'; then
  echo "Error: guest did not report a bootstrap name." >&2
  exit 1
fi
echo "Bootstrap ${BOOTSTRAP_NAME}"

aws ec2 detach-volume --volume-id "${VOLUME_ID}" --region "${REGION}" >/dev/null
i=0
while [ "${i}" -lt "${SEED_POLL_TRIES:-60}" ]; do
  vol_state=$(aws_text ec2 describe-volumes --volume-ids "${VOLUME_ID}" --query "Volumes[0].State")
  [ "${vol_state}" = "available" ] && break
  i=$((i + 1))
  sleep "${SEED_POLL_SECONDS:-10}"
done
[ "${vol_state}" = "available" ]

SNAPSHOT_ID=$(aws_text ec2 create-snapshot \
  --volume-id "${VOLUME_ID}" \
  --tag-specifications "ResourceType=snapshot,Tags=[{Key=Name,Value=${SEED_NAME}}]" \
  --query "SnapshotId")
echo "Snapshot ${SNAPSHOT_ID}"

i=0
while [ "${i}" -lt "${SEED_POLL_TRIES:-60}" ]; do
  snap_state=$(aws_text ec2 describe-snapshots --snapshot-ids "${SNAPSHOT_ID}" --query "Snapshots[0].State")
  [ "${snap_state}" = "completed" ] && break
  if [ "${snap_state}" = "error" ]; then
    echo "Error: snapshot ${SNAPSHOT_ID} entered error." >&2
    exit 1
  fi
  i=$((i + 1))
  sleep "${SEED_POLL_SECONDS:-10}"
done
[ "${snap_state}" = "completed" ]

IMAGE_ID=$(aws_text ec2 register-image \
  --name "${SEED_NAME}" \
  --architecture "${AWS_ARCH}" \
  --boot-mode uefi \
  --ena-support \
  --imds-support v2.0 \
  --virtualization-type hvm \
  --root-device-name /dev/xvda \
  --block-device-mappings "DeviceName=/dev/xvda,Ebs={SnapshotId=${SNAPSHOT_ID},VolumeSize=8,VolumeType=gp3,DeleteOnTermination=true}" \
  --tag-specifications "ResourceType=image,Tags=[{Key=Name,Value=${SEED_NAME}},{Key=Purpose,Value=ami-seed},{Key=Bootstrap,Value=${BOOTSTRAP_NAME}}]" \
  --query "ImageId")
if ! printf '%s\n' "${IMAGE_ID}" | grep -Eq '^ami-[0-9a-f]+$'; then
  echo "Error: register-image did not return an AMI id." >&2
  exit 1
fi
KEEP_SNAPSHOT=1
echo "AMI_ID=${IMAGE_ID}"
echo "AMI_NAME=${SEED_NAME}"
