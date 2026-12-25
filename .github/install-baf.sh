#!/bin/sh
# Installs the version of Baf that baf.toml asks for.
set -eu
version="$(sed -n 's/^baf = "\(.*\)"$/\1/p' baf.toml)"
curl -fsSL "https://raw.githubusercontent.com/baflang/baf/v$version/install.sh" -o "$RUNNER_TEMP/install.sh"
sh "$RUNNER_TEMP/install.sh" --version "$version" --prefix "$RUNNER_TEMP/baf"
echo "$RUNNER_TEMP/baf/bin" >> "$GITHUB_PATH"
