#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "Usage: $0 <cargo-dist-host-triple>" >&2
  exit 1
fi

dist_host="$1"
dist_version="0.31.0"

case "$dist_host" in
  aarch64-apple-darwin)
    sha256="decb01c64c12501931c3cac3111b368a7f48adf8d9e65455c08e5757b9a1fd6f"
    ;;
  aarch64-unknown-linux-gnu)
    sha256="382cc29ff91ef12a5bf78ad8ee1804661d24e2fbe64b1bdedd6078723b677ae5"
    ;;
  aarch64-unknown-linux-musl)
    sha256="2ce8104f4e10cbcb4b46eb892dd17b84237d8477f2de7aa024ce5a897447a489"
    ;;
  x86_64-apple-darwin)
    sha256="fd4d8f9f07802359cbcdc52bac3abd7d5201c4b73a7cbcdd6faca2232a389f0c"
    ;;
  x86_64-unknown-linux-gnu)
    sha256="cd355dab0b4c02fb59038fef87655550021d07f45f1d82f947a34ef98560abb8"
    ;;
  x86_64-unknown-linux-musl)
    sha256="1d46b93a785e8b666c0e7add581d747d53c3f29589cc3ef9aee60341ad899023"
    ;;
  *)
    echo "Unsupported cargo-dist host: $dist_host" >&2
    exit 1
    ;;
esac

tmp_dir="${RUNNER_TEMP:-/tmp}"
archive="${tmp_dir}/cargo-dist-${dist_host}.tar.xz"
curl --proto '=https' --tlsv1.2 --fail --silent --show-error --location --retry 3 \
  "https://github.com/axodotdev/cargo-dist/releases/download/v${dist_version}/cargo-dist-${dist_host}.tar.xz" \
  -o "$archive"

if command -v sha256sum > /dev/null 2>&1; then
  printf '%s  %s\n' "$sha256" "$archive" | sha256sum -c -
elif command -v shasum > /dev/null 2>&1; then
  printf '%s  %s\n' "$sha256" "$archive" | shasum -a 256 -c -
else
  echo "Neither sha256sum nor shasum is available to verify cargo-dist" >&2
  exit 1
fi

install_dir="${HOME}/.cargo/bin"
mkdir -p "$install_dir"
tar -xJf "$archive" -C "$install_dir" --strip-components=1 "cargo-dist-${dist_host}/dist"
chmod +x "${install_dir}/dist"

if [ -n "${GITHUB_PATH:-}" ]; then
  echo "$install_dir" >> "$GITHUB_PATH"
fi
