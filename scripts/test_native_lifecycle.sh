#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SPK="${1:-${ROOT}/dist/homegallery-0.0.0-x86_64.spk}"
MANYLINUX_IMAGE="quay.io/pypa/manylinux2014_x86_64:2024.11.03-3"

if [[ ! -f "$SPK" ]]; then
    printf 'Native SPK not found: %s\n' "$SPK" >&2
    printf 'Build one first with: bash scripts/build_native_runtime.sh 0.0.0 x86_64\n' >&2
    exit 2
fi

if command -v podman >/dev/null 2>&1; then
    CONTAINER_ENGINE=podman
    VOLUME_SUFFIX=:Z
elif command -v docker >/dev/null 2>&1; then
    CONTAINER_ENGINE=docker
    VOLUME_SUFFIX=
else
    printf 'Docker or Podman is required for the native lifecycle simulation.\n' >&2
    exit 2
fi

SPK="$(realpath "$SPK")"
TEST_DIR="$(mktemp -d "${TMPDIR:-/tmp}/home-gallery-native-lifecycle.XXXXXX")"
trap 'rm -rf "$TEST_DIR"' EXIT
cp "$SPK" "$TEST_DIR/input.spk"

"$CONTAINER_ENGINE" run --rm --user 0:0 \
    -v "$TEST_DIR:/test${VOLUME_SUFFIX}" \
    "$MANYLINUX_IMAGE" /bin/bash -s <<'CONTAINER_SCRIPT'
set -eu

mkdir -p /usr/syno/sbin /test/pkg/target /test/var
printf '%s\n' '#!/bin/sh' 'exit 0' > /usr/syno/sbin/synopkghelper
chmod 755 /usr/syno/sbin/synopkghelper

tar --warning=no-timestamp -xf /test/input.spk -C /test/pkg
tar --warning=no-timestamp -xzf /test/pkg/package.tgz -C /test/pkg/target

export SYNOPKG_PKGDEST=/test/pkg/target
export SYNOPKG_PKGVAR=/test/var
export SYNOPKG_PKGNAME=homegallery
export SYNOPKG_TEMP_LOGFILE=/test/install.log

assert_port() {
    expected="$1"
    actual="$(awk -F'"' '$2 == "PORT" { print $4; exit }' /test/var/config.json)"
    test "$actual" = "$expected"
}

assert_stopped() {
    test ! -e /test/var/home-gallery.pid
    if /test/pkg/scripts/start-stop-status status; then
        exit 1
    fi
}

start_and_check() {
    /test/pkg/scripts/start-stop-status start
    pid="$(< /test/var/home-gallery.pid)"
    kill -0 "$pid"
    test "$(readlink "/proc/$pid/exe")" = /test/pkg/target/bin/home-gallery
    status="$(curl -s -o /test/response.txt -w '%{http_code}' http://127.0.0.1:43181/)"
    test "$status" = 401
}

export SYNOPKG_PKG_STATUS=INSTALL
export wizard_home_gallery_url=https://nas.example.test:7443
export wizard_port=43181
export wizard_bind_address=127.0.0.1
/test/pkg/scripts/postinst
assert_port 43181
test "$(grep -c 'run-as' /test/pkg/conf/privilege)" = 1

mkdir -p /test/var/data/device
printf '%s\n' retained-user-profile > /test/var/data/device/profile.txt

# Clean install, start, duplicate start, stop, and restart.
start_and_check
/test/pkg/scripts/start-stop-status start
/test/pkg/scripts/start-stop-status stop
assert_stopped
start_and_check
/test/pkg/scripts/start-stop-status stop
assert_stopped

# Upgrade preserves package data and accepts new package settings.
export SYNOPKG_PKG_STATUS=UPGRADE
export wizard_home_gallery_url=https://nas.example.test:7444
export wizard_port=43182
/test/pkg/scripts/preupgrade
/test/pkg/scripts/postinst
assert_port 43182
test -f /test/var/data/device/profile.txt

# Roll back to the previous package settings and verify the service again.
export wizard_home_gallery_url=https://nas.example.test:7443
export wizard_port=43181
/test/pkg/scripts/preupgrade
/test/pkg/scripts/postinst
assert_port 43181
test -f /test/var/data/device/profile.txt
start_and_check
/test/pkg/scripts/start-stop-status stop
assert_stopped

# DSM stops a package before uninstall. The post-uninstall hook retains data.
/test/pkg/scripts/preuninst
/test/pkg/scripts/postuninst
rm -rf /test/pkg/target /test/pkg/scripts
test ! -e /test/pkg/target
test -f /test/var/data/device/profile.txt
test -z "$(find /test/var -type f \( -name '*.tmp' -o -name '*.tmp.*' \) -print -quit)"

# Reinstall recreates package files and configuration without deleting data.
mkdir -p /test/pkg/target
tar --warning=no-timestamp -xzf /test/pkg/package.tgz -C /test/pkg/target
tar --warning=no-timestamp -xf /test/input.spk -C /test/pkg scripts
export SYNOPKG_PKG_STATUS=INSTALL
export wizard_home_gallery_url=https://nas.example.test:7443
export wizard_port=43181
/test/pkg/scripts/postinst
assert_port 43181
test -f /test/var/data/device/profile.txt
start_and_check
/test/pkg/scripts/start-stop-status stop
assert_stopped
test -z "$(find /test/var -type f \( -name '*.tmp' -o -name '*.tmp.*' \) -print -quit)"
test -z "$(find /test/var -type f -name 'home-gallery.pid' -print -quit)"
CONTAINER_SCRIPT

printf '%s\n' 'Native SPK lifecycle simulation passed.'
