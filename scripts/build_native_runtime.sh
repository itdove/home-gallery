#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${1:-0.1.0}"
ARCH="${2:-x86_64}"

if [[ "$ARCH" != "x86_64" ]]; then
    printf 'Unsupported native SPK architecture: %s (currently supported: x86_64)\n' "$ARCH" >&2
    exit 2
fi

if ! command -v docker >/dev/null 2>&1; then
    printf 'Docker is required to build the DSM-compatible manylinux runtime.\n' >&2
    exit 2
fi

mkdir -p "$ROOT/build/native"
docker run --rm \
    -v "$ROOT:/workspace" \
    -w /workspace \
    quay.io/pypa/manylinux2014_x86_64:latest \
    /bin/bash -lc '
        PYTHON=/opt/python/cp312-cp312/bin/python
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
