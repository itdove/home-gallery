#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${1:-0.1.0}"
ARCH="${2:-x86_64}"
MANYLINUX_IMAGE="quay.io/pypa/manylinux2014_x86_64:2024.11.03-3"
PYTHON_RUNTIME_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20241016/cpython-3.12.7%2B20241016-x86_64-unknown-linux-gnu-install_only.tar.gz"

if [[ "$ARCH" != "x86_64" ]]; then
    printf 'Unsupported native SPK architecture: %s (currently supported: x86_64)\n' "$ARCH" >&2
    exit 2
fi

if command -v docker >/dev/null 2>&1; then
    CONTAINER_ENGINE=docker
    VOLUME_SUFFIX=
elif command -v podman >/dev/null 2>&1; then
    CONTAINER_ENGINE=podman
    # Podman on SELinux hosts needs the shared label to read the workspace mount.
    VOLUME_SUFFIX=:Z
else
    printf 'Docker or Podman is required to build the DSM-compatible manylinux runtime.\n' >&2
    exit 2
fi

mkdir -p "$ROOT/build/native"
"$CONTAINER_ENGINE" run --rm \
    -e "PYTHON_RUNTIME_URL=$PYTHON_RUNTIME_URL" \
    -v "$ROOT:/workspace${VOLUME_SUFFIX}" \
    -w /workspace \
    "$MANYLINUX_IMAGE" \
    /bin/bash -lc '
        PYTHON_DIR=/tmp/home-gallery-python
        curl -fsSL "${PYTHON_RUNTIME_URL}" -o /tmp/home-gallery-python.tar.gz
        rm -rf "$PYTHON_DIR"
        mkdir -p "$PYTHON_DIR"
        tar -xzf /tmp/home-gallery-python.tar.gz -C "$PYTHON_DIR" --strip-components=1
        PYTHON="$PYTHON_DIR/bin/python3"
        "$PYTHON" -m pip install --disable-pip-version-check \
            -r requirements.txt \
            "PyInstaller==6.22.3"
        "$PYTHON" -m PyInstaller \
            --noconfirm \
            --clean \
            --onedir \
            --name home-gallery \
            --distpath build/native/dist \
            --workpath build/native/work \
            --specpath build/native \
            --add-data "/workspace/static:static" \
            app.py
    '

python3 "$ROOT/scripts/build_native_spk.py" \
    --version "$VERSION" \
    --arch "$ARCH" \
    --binary-dir "$ROOT/build/native/dist/home-gallery" \
    --output "$ROOT/dist"
