#!/bin/bash

set -u

date_iso="$(date -Iseconds)"
arch="$(uname -m)"
kernel="$(uname -r)"
os_pretty="$(awk -F= '/^PRETTY_NAME=/{gsub(/"/, "", $2); print $2}' /etc/os-release 2>/dev/null)"

# Container detection (cgroup v1/v2, Docker, Podman, systemd-nspawn)
env_type="physical"
if [ -f "/.dockerenv" ]; then
  env_type="container:docker"
elif [ -f "/run/.containerenv" ]; then
  env_type="container:podman"
elif grep -qaE 'docker|containerd|kubepods|podman|lxc' /proc/1/cgroup 2>/dev/null; then
  env_type="container:cgroup"
elif tr '\0' '\n' < /proc/1/environ 2>/dev/null | grep -q '^container='; then
  c_val="$(tr '\0' '\n' < /proc/1/environ 2>/dev/null | awk -F= '/^container=/{print $2; exit}')"
  env_type="container:${c_val:-unknown}"
fi

# Memory limit (cgroup v2 first, fallback cgroup v1 / MemTotal)
mem_mib=""
if [ -r "/sys/fs/cgroup/memory.max" ]; then
  max_raw="$(cat /sys/fs/cgroup/memory.max 2>/dev/null)"
  if [ "$max_raw" != "max" ] && [ -n "$max_raw" ]; then
    mem_mib="$((max_raw / 1048576))MiB(cgroup)"
  fi
fi
if [ -z "$mem_mib" ]; then
  mem_mib="$(awk '/^MemTotal:/{printf "%dMiB(host)", $2/1024}' /proc/meminfo 2>/dev/null)"
fi

uid_val="$(id -u)"
gid_val="$(id -g)"
user_name="$(id -un 2>/dev/null || whoami)"

tools_found=""
for t in python3 git curl jq ssh rsync rclone rg fd fzf tmux sqlite3 nmap tcpdump gcc pip3 supercronic; do
  if command -v "$t" >/dev/null 2>&1; then
    tools_found="${tools_found} ${t}"
  fi
done

home_dir="${HOME:-/home/ai-agent}"
skills_dir="${home_dir}/agent/skills"
index_file="${skills_dir}/INDEX.md"

echo "Date: ${date_iso}"
echo "OS: ${os_pretty} (${arch}, kernel ${kernel})"
echo "Env: ${env_type}"
echo "Identity: ${user_name} (uid=${uid_val}, gid=${gid_val}) @ ${HOME:-/}"
#echo "Memory: ${mem_mib}"
echo "Tools:${tools_found}"
if [ -r "$index_file" ]; then
  full_dir="$(cd "$skills_dir" 2>/dev/null && pwd || printf '%s' "$skills_dir")"
  full_index="${full_dir}/INDEX.md"
  echo "Skills: ${full_dir} (index: ${full_index})"
fi
