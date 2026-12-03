#!/usr/bin/env bash

set -euo pipefail

brew install autoconf automake pkg-config shellcheck hub
dirs=( /opt/yb-build/{thirdparty,brew,tmp,llvm} )
sudo mkdir -p "${dirs[@]}"
sudo chmod 777 "${dirs[@]}"

# clockbound is built with ~/.cargo/bin/cargo, which the macOS 15 arm64 image lacks. Same Rust
# version as the Linux build images (docker_setup_scripts/install_rust.sh in yugabyte/build-infra).
readonly RUST_VERSION=1.89.0
brew install rustup
rustup_bin_dir=$(brew --prefix rustup)/bin
"$rustup_bin_dir/rustup" toolchain install "$RUST_VERSION" --profile minimal
"$rustup_bin_dir/rustup" default "$RUST_VERSION"
mkdir -p ~/.cargo/bin
ln -sf "$rustup_bin_dir/cargo" ~/.cargo/bin/cargo

export PYTHON="python3.9"
./build_and_release.sh
