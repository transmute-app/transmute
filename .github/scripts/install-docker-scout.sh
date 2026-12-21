#!/usr/bin/env bash
set -euo pipefail

# scout-action downloads its binary anonymously (docker/scout-action#116).
# Both workflows run on x64 Linux, including the scan of the arm64 image.
version=1.30.0
sha256=bd8d24896d2aa0f9e01d25830ac53cfd416a3254f8fbfce2cb10bcd7a1afe152
archive="$RUNNER_TEMP/docker-scout.tar.gz"
plugins="${DOCKER_CONFIG:-$HOME/.docker}/cli-plugins"

gh release download "v$version" --repo docker/scout-cli \
  --pattern "docker-scout_${version}_linux_amd64.tar.gz" --output "$archive"
echo "$sha256  $archive" | sha256sum -c -
mkdir -p "$plugins"
tar -xzf "$archive" -C "$plugins" docker-scout
