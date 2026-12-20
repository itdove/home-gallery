#!/usr/bin/env python3
"""Build and validate the noarch Synology DSM launcher package."""

from __future__ import annotations

import argparse
import gzip
import io
import json
import re
import shutil
import struct
import tarfile
import tempfile
import zlib
from functools import lru_cache
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "spk" / "home-gallery-launcher"
PACKAGE_NAME = "homegallerylauncher"
ICON_SIZES = (16, 24, 32, 48, 64, 72, 120, 256)
VERSION_PATTERN = re.compile(r"^[0-9]+(?:\.[0-9]+){1,3}(?:-[0-9A-Za-z.-]+)?$")


def png_chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


@lru_cache(maxsize=1)
def icon_canvas() -> list[list[tuple[int, int, int, int]]]:
    """Draw a supersampled, dependency-free Home Gallery launcher icon."""
    scale = 512
    canvas = [[(0, 0, 0, 0) for _ in range(scale)] for _ in range(scale)]

    def rounded_contains(
        x: float, y: float, left: float, top: float, right: float, bottom: float, radius: float
    ) -> bool:
        near_x = min(max(x, left + radius), right - radius)
        near_y = min(max(y, top + radius), bottom - radius)
        return (x - near_x) ** 2 + (y - near_y) ** 2 <= radius**2

    def rounded_rect(
        left: float,
        top: float,
        right: float,
        bottom: float,
        radius: float,
        color: tuple[int, int, int, int],
    ) -> None:
        left_px, top_px = int(left * scale), int(top * scale)
        right_px, bottom_px = int(right * scale), int(bottom * scale)
        radius_px = radius * scale
        for y in range(top_px, bottom_px):
            for x in range(left_px, right_px):
                if rounded_contains(x + 0.5, y + 0.5, left_px, top_px, right_px, bottom_px, radius_px):
                    canvas[y][x] = color

    def gradient_rect(
        left: float,
        top: float,
        right: float,
        bottom: float,
        radius: float,
        start: tuple[int, int, int],
        end: tuple[int, int, int],
    ) -> None:
        left_px, top_px = int(left * scale), int(top * scale)
        right_px, bottom_px = int(right * scale), int(bottom * scale)
        radius_px = radius * scale
        height = max(1, bottom_px - top_px - 1)
        for y in range(top_px, bottom_px):
            ratio = (y - top_px) / height
            color = tuple(round(a + (b - a) * ratio) for a, b in zip(start, end)) + (255,)
            for x in range(left_px, right_px):
                if rounded_contains(x + 0.5, y + 0.5, left_px, top_px, right_px, bottom_px, radius_px):
                    canvas[y][x] = color

    def polygon(points: list[tuple[float, float]], color: tuple[int, int, int, int]) -> None:
        scaled = [(x * scale, y * scale) for x, y in points]
        min_y = max(0, int(min(y for _, y in scaled)))
        max_y = min(scale - 1, int(max(y for _, y in scaled)) + 1)
        for y in range(min_y, max_y + 1):
            scan_y = y + 0.5
            intersections: list[float] = []
            for index, (x1, y1) in enumerate(scaled):
                x2, y2 = scaled[(index + 1) % len(scaled)]
                if (y1 <= scan_y < y2) or (y2 <= scan_y < y1):
                    intersections.append(x1 + (scan_y - y1) * (x2 - x1) / (y2 - y1))
            intersections.sort()
            for start, end in zip(intersections[::2], intersections[1::2]):
                left = max(0, int(start))
                right = min(scale - 1, int(end))
                for x in range(left, right + 1):
                    canvas[y][x] = color

    def circle(cx: float, cy: float, radius: float, color: tuple[int, int, int, int]) -> None:
        cx *= scale
        cy *= scale
        radius *= scale
        left = max(0, int(cx - radius))
        right = min(scale - 1, int(cx + radius))
        top = max(0, int(cy - radius))
        bottom = min(scale - 1, int(cy + radius))
        radius_squared = radius * radius
        for y in range(top, bottom + 1):
            for x in range(left, right + 1):
                if (x + 0.5 - cx) ** 2 + (y + 0.5 - cy) ** 2 <= radius_squared:
                    canvas[y][x] = color

    # Rounded midnight tile, framed photo, golden sun, and layered landscape.
    gradient_rect(0, 0, 1, 1, 0.19, (13, 27, 55), (25, 81, 111))
    rounded_rect(0.13, 0.14, 0.87, 0.86, 0.105, (182, 221, 229, 255))
    rounded_rect(0.16, 0.17, 0.84, 0.83, 0.085, (246, 251, 247, 255))
    gradient_rect(0.215, 0.225, 0.785, 0.775, 0.055, (151, 220, 233), (71, 154, 188))
    circle(0.654, 0.381, 0.105, (255, 221, 143, 255))
    circle(0.654, 0.381, 0.076, (255, 190, 83, 255))

    polygon(
        [(0.218, 0.681), (0.410, 0.462), (0.535, 0.588), (0.650, 0.454),
         (0.784, 0.665), (0.784, 0.775), (0.218, 0.775)],
        (43, 111, 132, 255),
    )
    polygon(
        [(0.315, 0.570), (0.410, 0.462), (0.478, 0.531), (0.436, 0.516),
         (0.408, 0.535), (0.381, 0.514)],
        (236, 248, 235, 255),
    )
    polygon(
        [(0.218, 0.714), (0.366, 0.594), (0.475, 0.687), (0.594, 0.558),
         (0.784, 0.716), (0.784, 0.775), (0.218, 0.775)],
        (25, 77, 82, 255),
    )
    polygon(
        [(0.350, 0.775), (0.376, 0.681), (0.401, 0.775)],
        (13, 58, 68, 255),
    )
    polygon(
        [(0.376, 0.662), (0.344, 0.716), (0.408, 0.716)],
        (34, 112, 96, 255),
    )
    polygon(
        [(0.376, 0.634), (0.351, 0.682), (0.401, 0.682)],
        (46, 136, 108, 255),
    )
    polygon(
        [(0.649, 0.276), (0.660, 0.304), (0.690, 0.315), (0.660, 0.326),
         (0.649, 0.355), (0.638, 0.326), (0.608, 0.315), (0.638, 0.304)],
        (255, 248, 222, 255),
    )
    return canvas


def icon_png(size: int) -> bytes:
    """Return an antialiased PNG resized from the shared vector-like canvas."""
    canvas = icon_canvas()
    scale = len(canvas)

    rows = bytearray()
    for out_y in range(size):
        rows.append(0)  # PNG filter: None
        for out_x in range(size):
            left, right = out_x * scale / size, (out_x + 1) * scale / size
            top, bottom = out_y * scale / size, (out_y + 1) * scale / size
            totals = [0.0, 0.0, 0.0, 0.0]
            weight_sum = 0.0
            for source_y in range(int(top), min(scale, int(bottom + 0.999999))):
                weight_y = min(bottom, source_y + 1) - max(top, source_y)
                for source_x in range(int(left), min(scale, int(right + 0.999999))):
                    weight_x = min(right, source_x + 1) - max(left, source_x)
                    weight = weight_x * weight_y
                    pixel = canvas[source_y][source_x]
                    for channel in range(4):
                        totals[channel] += pixel[channel] * weight
                    weight_sum += weight
            rows.extend(round(value / weight_sum) for value in totals)

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header) + png_chunk(
        b"IDAT", zlib.compress(bytes(rows), level=9)
    ) + png_chunk(b"IEND", b"")


def add_bytes(tar: tarfile.TarFile, name: str, data: bytes, mode: int = 0o644) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = mode
    info.uid = 0
    info.gid = 0
    info.uname = "root"
    info.gname = "root"
    info.mtime = 0
    tar.addfile(info, io.BytesIO(data))


def add_directory(tar: tarfile.TarFile, name: str) -> None:
    info = tarfile.TarInfo(name.rstrip("/") + "/")
    info.type = tarfile.DIRTYPE
    info.mode = 0o755
    info.uid = 0
    info.gid = 0
    info.uname = "root"
    info.gname = "root"
    info.mtime = 0
    tar.addfile(info)


def add_tree(tar: tarfile.TarFile, base: Path, prefix: str = "") -> None:
    for path in sorted(base.rglob("*")):
        name = str(Path(prefix) / path.relative_to(base)) if prefix else str(path.relative_to(base))
        if path.is_dir():
            add_directory(tar, name)
        else:
            add_bytes(tar, name, path.read_bytes(), path.stat().st_mode & 0o777)


def build(version: str, output_dir: Path) -> Path:
    if not VERSION_PATTERN.fullmatch(version):
        raise ValueError("version must look like 1.2.3 or 1.2.3-rc.1")
    output_dir.mkdir(parents=True, exist_ok=True)

    package_info = "\n".join(
        (
            'package="homegallerylauncher"',
            f'version="{version}"',
            'displayname="Home Gallery Launcher"',
            'description="Adds a DSM desktop shortcut to an existing Home Gallery service."',
            'maintainer="itdove"',
            'arch="noarch"',
            'os_min_ver="7.0-40000"',
            'dsmuidir="ui"',
            'dsmappname="com.homegallery.launcher"',
            "",
        )
    ).encode()

    with tempfile.TemporaryDirectory(prefix="home-gallery-spk-") as temp:
        staging = Path(temp)
        payload = staging / "payload"
        payload.mkdir()
        add_tree_to_directory(SOURCE / "ui", payload / "ui")
        (payload / "ui" / "images").mkdir(parents=True, exist_ok=True)
        for size in ICON_SIZES:
            (payload / "ui" / "images" / f"icon_{size}.png").write_bytes(icon_png(size))

        package_tgz = staging / "package.tgz"
        with package_tgz.open("wb") as raw_gzip:
            with gzip.GzipFile(fileobj=raw_gzip, mode="wb", filename="", mtime=0) as gzip_file:
                with tarfile.open(fileobj=gzip_file, mode="w", format=tarfile.GNU_FORMAT) as payload_tar:
                    add_tree(payload_tar, payload)

        outer = staging / "spk"
        outer.mkdir()
        (outer / "INFO").write_bytes(package_info)
        (outer / "package.tgz").write_bytes(package_tgz.read_bytes())
        shutil.copy2(ROOT / "LICENSE", outer / "LICENSE")
        (outer / "PACKAGE_ICON.PNG").write_bytes(icon_png(64))
        (outer / "PACKAGE_ICON_256.PNG").write_bytes(icon_png(256))

        wizard_source = SOURCE / "WIZARD_UIFILES" / "install_uifile"
        wizard_data = wizard_source.read_bytes()
        json.loads(wizard_data)
        (outer / "WIZARD_UIFILES").mkdir()
        (outer / "WIZARD_UIFILES" / "install_uifile").write_bytes(wizard_data)

        scripts_dir = outer / "scripts"
        scripts_dir.mkdir()
        for script in sorted((SOURCE / "scripts").iterdir()):
            if not script.is_file():
                continue
            target = scripts_dir / script.name
            target.write_bytes(script.read_bytes())
            target.chmod(0o755)

        privilege_source = SOURCE / "conf" / "privilege"
        privilege_data = privilege_source.read_bytes()
        privilege_config = json.loads(privilege_data)
        if privilege_config.get("defaults", {}).get("run-as") != "package":
            raise ValueError("conf/privilege must declare defaults.run-as as package")
        (outer / "conf").mkdir()
        (outer / "conf" / "privilege").write_bytes(privilege_data)

        package_path = output_dir / f"{PACKAGE_NAME}-{version}-noarch.spk"
        with tarfile.open(package_path, "w", format=tarfile.GNU_FORMAT) as spk:
            add_tree(spk, outer)

    validate(package_path, version)
    return package_path


def add_tree_to_directory(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        destination = target / relative
        if path.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(path.read_bytes())
            destination.chmod(path.stat().st_mode & 0o777)


def extract_required(archive, name):
    extracted = archive.extractfile(name)
    if extracted is None:
        raise ValueError(f"SPK is missing required entry: {name}")
    return extracted


def validate(package_path: Path, expected_version: str) -> None:
    with tarfile.open(package_path, "r:") as spk:
        members = {member.name: member for member in spk.getmembers()}
        required = {
            "INFO",
            "package.tgz",
            "PACKAGE_ICON.PNG",
            "PACKAGE_ICON_256.PNG",
            "LICENSE",
            "WIZARD_UIFILES/install_uifile",
            "conf/privilege",
            "scripts/postinst",
            "scripts/start-stop-status",
        }
        missing = required - members.keys()
        if missing:
            raise ValueError(f"SPK is missing required entries: {', '.join(sorted(missing))}")

        info = extract_required(spk, "INFO")
        info_text = info.read().decode()
        if 'thirdparty=' in info_text:
            raise ValueError("INFO must not include the legacy thirdparty field")
        for field in (
            f'version="{expected_version}"',
            'arch="noarch"',
            'dsmuidir="ui"',
            'dsmappname="com.homegallery.launcher"',
        ):
            if field not in info_text:
                raise ValueError(f"INFO is missing {field}")

        license_file = extract_required(spk, "LICENSE")
        license_text = license_file.read().decode()
        if "Apache License" not in license_text or "Version 2.0" not in license_text:
            raise ValueError("SPK LICENSE must contain the Apache License, Version 2.0")

        privilege_file = extract_required(spk, "conf/privilege")
        privilege_config = json.loads(privilege_file.read())
        if privilege_config.get("defaults", {}).get("run-as") != "package":
            raise ValueError("SPK must declare defaults.run-as as package")

        inner_file = extract_required(spk, "package.tgz")
        inner_bytes = inner_file.read()
        with tarfile.open(fileobj=io.BytesIO(inner_bytes), mode="r:gz") as payload:
            payload_names = {member.name for member in payload.getmembers()}
            if "ui/config" not in payload_names:
                raise ValueError("package.tgz does not contain ui/config")
            if not any(name.startswith("ui/images/icon_") for name in payload_names):
                raise ValueError("package.tgz does not contain DSM menu icons")

        icon = extract_required(spk, "PACKAGE_ICON_256.PNG")
        if not icon.read().startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("PACKAGE_ICON_256.PNG is not a PNG")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default="0.1.0")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()

    package_path = build(args.version, args.output)
    print(f"Built and validated {package_path}")


if __name__ == "__main__":
    main()
