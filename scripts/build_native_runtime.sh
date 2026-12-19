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
        BUILD_PYTHON="$PYTHON"
        # The manylinux CPython distribution is normally suitable for binary
        # compatibility, but some revisions are built without libpython. PyInstaller
        # needs a shared interpreter, so build one in the same glibc environment
        # rather than falling back to the newer Ubuntu runner libraries.
        if ! "$PYTHON" - <<'PY'
import pathlib
import sysconfig

libdir = sysconfig.get_config_var("LIBDIR")
ldlibrary = sysconfig.get_config_var("LDLIBRARY")
if not libdir or not ldlibrary or not pathlib.Path(libdir, ldlibrary).is_file():
    raise SystemExit(1)
PY
        then
            PYTHON_VERSION=3.12.16
            mkdir -p /tmp/python-source
            yum install -y libffi-devel openssl-devel
            cd /tmp/python-source
            curl --fail --silent --show-error --location --output Python.tgz \
                "https://www.python.org/ftp/python/${PYTHON_VERSION}/Python-${PYTHON_VERSION}.tgz"
            tar -xzf Python.tgz
            cd "Python-${PYTHON_VERSION}"
            ./configure \
                --prefix=/opt/python-shared \
                --enable-shared \
                --with-ensurepip=install \
                --disable-test-modules
            make -j"$(nproc)"
            make altinstall
            PYTHON=/opt/python-shared/bin/python3.12
            export LD_LIBRARY_PATH=/opt/python-shared/lib${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}
        fi
        cd /workspace
        if "$PYTHON" -c "import ssl" >/dev/null 2>&1; then
            "$PYTHON" -m pip install --disable-pip-version-check \
                -r /workspace/requirements.txt \
                "PyInstaller==6.22.3"
        else
            mkdir -p /tmp/python-wheels
            "$BUILD_PYTHON" -m pip download --disable-pip-version-check \
                --dest /tmp/python-wheels \
                -r /workspace/requirements.txt \
                "PyInstaller==6.22.3"
            "$PYTHON" -m pip install --no-index --find-links /tmp/python-wheels \
                -r /workspace/requirements.txt \
                "PyInstaller==6.22.3"
        fi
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
