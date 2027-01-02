#!/bin/sh
set -eu

if command -v cargo > /dev/null 2>&1; then
  exit 0
fi

rustup_version="1.29.4"
arch="$(uname -m)"

case "$arch" in
  x86_64)
    rustup_arch="x86_64-unknown-linux-gnu"
    rustup_sha256="dd881cd289f588cae10e098b675fe77e2dc66cba7246a2ef2381f33a0f363c13"
    ;;
  aarch64|arm64)
    rustup_arch="aarch64-unknown-linux-gnu"
    rustup_sha256="62688ed6e38d7331725d3d7d6029811188350be85d74f07f6edf22929a8a9125"
    ;;
  *)
    echo "Unsupported architecture: $arch" >&2
    exit 1
    ;;
esac

tmp_dir="${RUNNER_TEMP:-/tmp}"
rustup_bin="${tmp_dir}/rustup-init"
curl --proto '=https' --tlsv1.2 --fail --silent --show-error --location --retry 3 \
  "https://static.rust-lang.org/rustup/archive/${rustup_version}/${rustup_arch}/rustup-init" \
  -o "$rustup_bin"
printf '%s  %s\n' "$rustup_sha256" "$rustup_bin" | sha256sum -c -
chmod +x "$rustup_bin"
"$rustup_bin" -y

if [ -n "${GITHUB_PATH:-}" ]; then
  echo "${HOME}/.cargo/bin" >> "$GITHUB_PATH"
fi
