#!/usr/bin/env python3
"""Package a self-contained native Home Gallery executable as a Synology SPK."""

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
from pathlib import Path

from build_launcher import add_tree, icon_png


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "skp" / "home-gallery"
PACKAGE_NAME = "homegallery"
VERSION_PATTERN = re.compile(r"^[0-9]+(?:\.[0-9]+){1,3}(?:-[0-9A-Za-z.-]+)?$")
ELF_MACHINE = {"x86_64": 62}
ICON_SIZES = (16, 24, 32, 48, 64, 72, 120, 256)
PROJECT_URL = "https://github.com/itdove/home-gallery"
SUPPORT_URL = f"{PROJECT_URL}/discussions"


def add_directory_tree(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for path in source.rglob("*"):
        destination = target / path.relative_to(source)
        if path.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)


def extract_required(archive, name):
    extracted = archive.extractfile(name)
    if extracted is None:
        raise ValueError(f"SPK is missing required entry: {name}")
    return extracted


def build(version: str, arch: str, binary_dir: Path, output_dir: Path) -> Path:
    if not VERSION_PATTERN.fullmatch(version):
        raise ValueError("version must look like 1.2.3 or 1.2.3-rc.1")
    if arch not in ELF_MACHINE:
        raise ValueError(f"unsupported architecture: {arch}")
    binary = binary_dir / "home-gallery"
    if not binary.is_file() or not binary.stat().st_mode & 0o111:
        raise ValueError(f"PyInstaller executable is missing or not executable: {binary}")

    output_dir.mkdir(parents=True, exist_ok=True)
    package_info = "\n".join(
        (
            'package="homegallery"',
            f'version="{version}"',
            'displayname="Home Gallery"',
            'description="Photo slideshow dashboard. Convenience application, not a security product or backup solution; no guarantee against data loss or system failure. Maintain current NAS backups."',
            'maintainer="itdove"',
            f'maintainer_url="{PROJECT_URL}"',
            f'support_url="{SUPPORT_URL}"',
            f'arch="{arch}"',
            'os_min_ver="7.0-40000"',
            'dsmuidir="ui"',
            'dsmappname="com.homegallery.native"',
            "",
        )
    ).encode()

    with tempfile.TemporaryDirectory(prefix="home-gallery-native-spk-") as temp:
        staging = Path(temp)
        payload = staging / "payload"
        (payload / "bin").mkdir(parents=True)
        add_directory_tree(binary_dir, payload / "bin")
        add_directory_tree(SOURCE / "ui", payload / "ui")
        add_directory_tree(SOURCE / "port_conf", payload / "port_conf")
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

        wizard_path = SOURCE / "WIZARD_UIFILES" / "install_uifile"
        wizard_data = wizard_path.read_bytes()
        json.loads(wizard_data)
        (outer / "WIZARD_UIFILES").mkdir()
        (outer / "WIZARD_UIFILES" / "install_uifile").write_bytes(wizard_data)
        upgrade_wizard_path = SOURCE / "WIZARD_UIFILES" / "upgrade_uifile"
        upgrade_wizard_data = upgrade_wizard_path.read_bytes()
        json.loads(upgrade_wizard_data)
        (outer / "WIZARD_UIFILES" / "upgrade_uifile").write_bytes(upgrade_wizard_data)

        privilege_data = (SOURCE / "conf" / "privilege").read_bytes()
        privilege = json.loads(privilege_data)
        if privilege.get("defaults", {}).get("run-as") != "package":
            raise ValueError("conf/privilege must declare defaults.run-as as package")
        resource_data = (SOURCE / "conf" / "resource").read_bytes()
        resource = json.loads(resource_data)
        if resource.get("port-config", {}).get("protocol-file") != "port_conf/homegallery.sc":
            raise ValueError("conf/resource must declare the Home Gallery port protocol file")
        (outer / "conf").mkdir()
        (outer / "conf" / "privilege").write_bytes(privilege_data)
        (outer / "conf" / "resource").write_bytes(resource_data)

        scripts_dir = outer / "scripts"
        scripts_dir.mkdir()
        for script in sorted((SOURCE / "scripts").iterdir()):
            if script.is_file():
                target = scripts_dir / script.name
                target.write_bytes(script.read_bytes())
                target.chmod(0o755)

        package_path = output_dir / f"{PACKAGE_NAME}-{version}-{arch}.spk"
        with tarfile.open(package_path, "w", format=tarfile.GNU_FORMAT) as spk:
            add_tree(spk, outer)

    validate(package_path, version, arch)
    return package_path


def validate(package_path: Path, expected_version: str, arch: str) -> None:
    with tarfile.open(package_path, "r:") as spk:
        members = {member.name: member for member in spk.getmembers()}
        required = {
            "INFO",
            "package.tgz",
            "PACKAGE_ICON.PNG",
            "PACKAGE_ICON_256.PNG",
            "LICENSE",
            "WIZARD_UIFILES/install_uifile",
            "WIZARD_UIFILES/upgrade_uifile",
            "conf/privilege",
            "conf/resource",
            "scripts/postinst",
            "scripts/start-stop-status",
        }
        missing = required - members.keys()
        if missing:
            raise ValueError(f"SPK is missing required entries: {', '.join(sorted(missing))}")

        info_file = extract_required(spk, "INFO")
        info_text = info_file.read().decode()
        if 'thirdparty=' in info_text:
            raise ValueError("INFO must not include the legacy thirdparty field")
        for field in (
            f'version="{expected_version}"',
            'displayname="Home Gallery"',
            'description="Photo slideshow dashboard. Convenience application, not a security product or backup solution; no guarantee against data loss or system failure. Maintain current NAS backups."',
            'maintainer="itdove"',
            f'maintainer_url="{PROJECT_URL}"',
            f'support_url="{SUPPORT_URL}"',
            f'arch="{arch}"',
            'os_min_ver="7.0-40000"',
            'dsmuidir="ui"',
            'dsmappname="com.homegallery.native"',
        ):
            if field not in info_text:
                raise ValueError(f"INFO is missing {field}")

        privilege_file = extract_required(spk, "conf/privilege")
        privilege = json.loads(privilege_file.read())
        if privilege.get("defaults", {}).get("run-as") != "package":
            raise ValueError("SPK must declare defaults.run-as as package")
        resource_file = extract_required(spk, "conf/resource")
        resource = json.loads(resource_file.read())
        if resource.get("port-config", {}).get("protocol-file") != "port_conf/homegallery.sc":
            raise ValueError("SPK must declare the Home Gallery port protocol file")
        license_file = extract_required(spk, "LICENSE")
        license_text = license_file.read().decode()
        if "Apache License" not in license_text or "Version 2.0" not in license_text:
            raise ValueError("SPK LICENSE must contain the Apache License, Version 2.0")

        package_tgz_file = extract_required(spk, "package.tgz")
        with tarfile.open(fileobj=io.BytesIO(package_tgz_file.read()), mode="r:gz") as payload:
            payload_members = {member.name: member for member in payload.getmembers()}
            binary_member = payload_members.get("bin/home-gallery")
            if binary_member is None or not binary_member.isfile() or not binary_member.mode & 0o111:
                raise ValueError("package.tgz is missing its executable bin/home-gallery")
            for static_page in ("index.html", "settings.html", "package-settings.html"):
                if f"bin/_internal/static/{static_page}" not in payload_members:
                    raise ValueError(f"PyInstaller bundle is missing static/{static_page}")
            ui_config = payload.extractfile("ui/config")
            if ui_config is None:
                raise ValueError("package.tgz is missing ui/config")
            ui_config_data = json.loads(ui_config.read())
            settings_entry = ui_config_data.get(".url", {}).get("com.homegallery.native.settings", {})
            settings_url = settings_entry.get("url") if isinstance(settings_entry, dict) else None
            if (
                not isinstance(settings_entry, dict)
                or settings_entry.get("allUsers") is not False
                or not isinstance(settings_url, str)
                or not settings_url.rstrip("/").endswith("/package-settings")
            ):
                raise ValueError("ui/config must expose an administrator-only package settings shortcut")
            if not any(name.startswith("ui/images/icon_") for name in payload_members):
                raise ValueError("package.tgz is missing DSM menu icons")
            protocol_file = payload.extractfile("port_conf/homegallery.sc")
            if protocol_file is None:
                raise ValueError("package.tgz is missing the Home Gallery port protocol file")
            protocol_text = protocol_file.read().decode()
            if (
                'title="Home Gallery"' not in protocol_text
                or 'port_forward="no"' not in protocol_text
                or 'dst.ports="3081/tcp"' not in protocol_text
            ):
                raise ValueError("Home Gallery port protocol file must default to TCP port 3081")

            binary_file = extract_required(payload, "bin/home-gallery")
            elf = binary_file.read(20)
            if elf[:4] != b"\x7fELF" or struct.unpack("<H", elf[18:20])[0] != ELF_MACHINE[arch]:
                raise ValueError(f"Executable does not match the declared {arch} architecture")

        wizard_file = extract_required(spk, "WIZARD_UIFILES/install_uifile")
        wizard = json.loads(wizard_file.read())
        wizard_description = " ".join(
            item.get("desc", "")
            for step in wizard
            for item in step["items"]
        ).casefold()
        if (
            "does not create this rule" not in wizard_description
            or "synology photos" not in wizard_description
            or "photo folders" not in wizard_description
        ):
            raise ValueError("Install wizard must explain proxy setup and Synology Photos permissions")
        keys = [
            subitem["key"]
            for step in wizard
            for item in step["items"]
            for subitem in item.get("subitems", [])
        ]
        if len(keys) != len(set(keys)):
            raise ValueError("Install wizard field keys must be unique")
        required_wizard_keys = {
            "wizard_home_gallery_url",
            "wizard_port",
            "wizard_bind_address",
        }
        if not required_wizard_keys.issubset(keys):
            raise ValueError("Install wizard is missing required DSM-session settings")
        upgrade_wizard_file = extract_required(spk, "WIZARD_UIFILES/upgrade_uifile")
        upgrade_wizard = json.loads(upgrade_wizard_file.read())
        upgrade_keys = [
            subitem["key"]
            for step in upgrade_wizard
            for item in step["items"]
            for subitem in item.get("subitems", [])
        ]
        if upgrade_keys != ["wizard_home_gallery_url", "wizard_port"]:
            raise ValueError("Upgrade wizard must offer only optional Gallery URL and local port updates")
        upgrade_description = " ".join(
            item.get("desc", "")
            for step in upgrade_wizard
            for item in step["items"]
        ).casefold()
        if "does not create the proxy rule" not in upgrade_description:
            raise ValueError("Upgrade wizard must explain that DSM reverse-proxy setup is manual")
        forbidden_wizard_keys = {
            "wizard_synology_url",
            "wizard_synology_api_url",
            "wizard_synology_api_prefix",
            "wizard_synology_username",
            "wizard_synology_password",
            "wizard_auth_mode",
            "wizard_oidc_discovery_url",
            "wizard_oidc_client_id",
            "wizard_oidc_client_secret",
            "wizard_oidc_redirect_uri",
            "wizard_oidc_scopes",
            "wizard_oidc_allowed_users",
        }
        if forbidden_wizard_keys.intersection(keys):
            raise ValueError("Native SPK must not request shared DSM or OIDC credentials")

        postinst_file = extract_required(spk, "scripts/postinst")
        postinst = postinst_file.read().decode()
        if (
            "AUTH_MODE=dsm" not in postinst
            or 'SYNOLOGY_API_URL=""' not in postinst
            or 'SYNOLOGY_URL="https://${gallery_host}:${dsm_https_port}"' not in postinst
            or 'HOME_GALLERY_LAUNCH_URL="$wizard_home_gallery_url"' not in postinst
            or "wizard_synology_password" in postinst
            or "SYNOLOGY_PASSWORD" in postinst
        ):
            raise ValueError("Native SPK installer must use DSM sessions and the same-host HTTPS Photos API without shared credentials")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default="0.1.0")
    parser.add_argument("--arch", choices=sorted(ELF_MACHINE), required=True)
    parser.add_argument("--binary-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()

    package_path = build(args.version, args.arch, args.binary_dir, args.output)
    print(f"Built and validated {package_path}")


if __name__ == "__main__":
    main()
