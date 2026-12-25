#!/bin/sh
# Makes the .deb and .rpm from a program that is already built. Needs Docker.
# Usage: packaging/linux/build.sh PROGRAM amd64|arm64 VERSION FOLDER
set -eu
[ $# = 4 ] || { sed -n 3p "$0"; exit 2; }
root=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$4"
tmp=$(mktemp -d)
# Copied instead of mounted: Docker on a Mac does not see every folder
box=$(docker create -w /src -e ARCH="$2" -e VERSION="$3" --entrypoint sh goreleaser/nfpm:v2.49.2 -c \
    'chmod 755 /in/telegrafpy && mkdir /out && for f in deb rpm; do nfpm package -f packaging/linux/nfpm.yaml -p $f -t /out/ || exit 1; done')
trap 'docker rm -f "$box" >/dev/null; rm -rf "$tmp"' EXIT
mkdir -p "$tmp/src/packaging" "$tmp/src/config" "$tmp/in"
cp -R "$root/packaging/linux" "$tmp/src/packaging/"
cp "$root/config/system_basic.toml" "$tmp/src/config/"
cp "$root/LICENSE" "$tmp/src/"
sed 's#^ExecStart=.*#ExecStart=/usr/bin/telegrafpy --config /etc/telegrafpy/telegrafpy.toml#' \
    "$root/systemd/telegrafpy.service" > "$tmp/in/telegrafpy.service"
cp "$1" "$tmp/in/telegrafpy"
docker cp -q "$tmp/src" "$box:/"
docker cp -q "$tmp/in" "$box:/"
docker start -a "$box"
docker cp -q "$box:/out/." "$4"
