#!/bin/sh
# Start the Fairy Goodmothers server with uv and a Python that uv manages, so the volunteer installs nothing.
# uv comes from PATH, from Claude Desktop's own copy, from our cache, or is downloaded once: the same version and
# SHA-256 checksums Claude Desktop pins. Nothing may print to stdout: it carries the MCP messages.
set -eu
root=$(cd "$(dirname "$0")" && pwd)
version=0.9.7
case "$(uname -s)" in
  Darwin) cache="$HOME/Library/Caches/fairy-goodmothers" desktop="$HOME/Library/Application Support/Claude/uv-runtime" ;;
  *) cache="${XDG_CACHE_HOME:-$HOME/.cache}/fairy-goodmothers" desktop="${XDG_CONFIG_HOME:-$HOME/.config}/Claude/uv-runtime" ;;
esac

find_uv() {
  if command -v uv >/dev/null 2>&1; then command -v uv; return 0; fi
  for candidate in "$desktop"/uv-*/uv "$cache/uv-$version/uv"; do
    if [ -x "$candidate" ]; then echo "$candidate"; return 0; fi
  done
  case "$(uname -s)-$(uname -m)" in
    Darwin-arm64) asset=uv-aarch64-apple-darwin sum=35572b9619fc14d67fc1cd72582c3cfc5c9c66d97f310192e04f26fb3fe96005 ;;
    Darwin-x86_64) asset=uv-x86_64-apple-darwin sum=41946d87e1576c297d6d3cca88b089b6942b8777a5a25e70de1ef8c57b94b9cf ;;
    Linux-aarch64|Linux-arm64) asset=uv-aarch64-unknown-linux-gnu sum=8b3d31a154673c6d357727d2083a33525b515589d153fa5b5455e1db9e9e6363 ;;
    Linux-x86_64) asset=uv-x86_64-unknown-linux-gnu sum=b26fcc8dfa1c39b5a5613445af3be3eefda45d9a39359bee271eafe34913583e ;;
    *) echo "fairy-goodmothers: no uv download for $(uname -s) $(uname -m)" >&2; return 1 ;;
  esac
  tmp=$(mktemp -d)
  curl -fsSL --retry 2 "https://github.com/astral-sh/uv/releases/download/$version/$asset.tar.gz" -o "$tmp/uv.tar.gz"
  actual=$( (shasum -a 256 "$tmp/uv.tar.gz" 2>/dev/null || sha256sum "$tmp/uv.tar.gz") | cut -d' ' -f1)
  if [ "$actual" != "$sum" ]; then
    rm -rf "$tmp"; echo "fairy-goodmothers: the uv download didn't match its checksum" >&2; return 1
  fi
  tar -xzf "$tmp/uv.tar.gz" -C "$tmp"
  mkdir -p "$cache/uv-$version"
  mv "$tmp/$asset/uv" "$cache/uv-$version/uv"
  chmod 755 "$cache/uv-$version/uv"
  rm -rf "$tmp"
  echo "$cache/uv-$version/uv"
}

uv=$(find_uv)
export UV_PYTHON_PREFERENCE=only-managed  # never a system or Microsoft Store Python
exec "$uv" run --quiet --no-project --python 3.12 "$root/fgm_server.py"
