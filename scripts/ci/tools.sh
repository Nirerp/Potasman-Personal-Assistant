#!/usr/bin/env bash
set -euo pipefail
# Verify the release asset before running it. Linux x86-64 runners only.
dest=${RUNNER_TEMP:-/tmp}/financial-ci
mkdir -p "$dest"
install_tool() {
  local repo=$1 tag=$2 file=$3 sha=$4 tool=$5
  curl -fsSL --retry 3 "https://github.com/$repo/releases/download/v$tag/$file" -o "$dest/$file"
  echo "$sha  $dest/$file" | sha256sum --check
  tar -xzf "$dest/$file" -C "$dest" "$tool"
}
install_tool gitleaks/gitleaks 8.30.1 gitleaks_8.30.1_linux_x64.tar.gz 551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb gitleaks
install_tool rhysd/actionlint 1.7.12 actionlint_1.7.12_linux_amd64.tar.gz 8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8 actionlint
install_tool aquasecurity/trivy 0.77.0 trivy_0.77.0_Linux-64bit.tar.gz c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6 trivy
if [[ -n "${GITHUB_PATH:-}" ]]; then echo "$dest" >> "$GITHUB_PATH"; fi
