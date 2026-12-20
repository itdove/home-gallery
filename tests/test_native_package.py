import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
RESOURCE_PATH = ROOT / "spk" / "home-gallery-native" / "conf" / "resource"
PROTOCOL_PATH = ROOT / "spk" / "home-gallery-native" / "port_conf" / "homegallery.sc"
PORT_CHECK_PATH = ROOT / "spk" / "home-gallery-native" / "scripts" / "port-check"
PREINST_PATH = ROOT / "spk" / "home-gallery-native" / "scripts" / "preinst"


class NativePackageMetadataTests(unittest.TestCase):
    def test_resource_declares_port_protocol_file(self):
        resource = json.loads(RESOURCE_PATH.read_text(encoding="utf-8"))

        self.assertEqual(
            "port_conf/homegallery.sc",
            resource["port-config"]["protocol-file"],
        )

    def test_protocol_defaults_to_non_forwarded_tcp_port_3081(self):
        protocol = PROTOCOL_PATH.read_text(encoding="utf-8")

        self.assertIn('port_forward="no"', protocol)
        self.assertIn('dst.ports="3081/tcp"', protocol)


class NativePackagePortCheckTests(unittest.TestCase):
    def write_command(self, directory, name, output):
        command = directory / name
        command.write_text(
            "#!/bin/sh\nprintf '%s\\n' " + repr(output) + "\n",
            encoding="utf-8",
        )
        command.chmod(0o755)

    def run_preinst(self, port, servicetool_output="", ss_output=""):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            self.write_command(fake_bin, "servicetool", servicetool_output)
            self.write_command(fake_bin, "ss", ss_output)
            log_path = root / "install.log"
            env = os.environ.copy()
            env.update({
                "PATH": str(fake_bin) + os.pathsep + env["PATH"],
                "SYNOPKG_TEMP_LOGFILE": str(log_path),
                "wizard_port": str(port),
            })
            result = subprocess.run(
                ["sh", str(PREINST_PATH)],
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            message = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
            return result, message

    def test_registered_dsm_conflict_is_rejected(self):
        result, message = self.run_preinst(
            3081,
            servicetool_output="IsConflict: true Port: 3081 Protocol: tcp ServiceName: Docker",
        )

        self.assertNotEqual(0, result.returncode)
        self.assertIn("already registered by another DSM service", message)

    def test_own_dsm_registration_is_not_treated_as_a_conflict(self):
        result, message = self.run_preinst(
            3081,
            servicetool_output="IsConflict: true Port: 3081 Protocol: tcp ServiceName: homegallery",
        )

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", message)

    def test_listening_socket_conflict_is_rejected(self):
        result, message = self.run_preinst(
            3080,
            servicetool_output="IsConflict: false Port: 3080 Protocol: tcp ServiceName: (null)",
            ss_output="LISTEN 0 128 127.0.0.1:3080 0.0.0.0:*",
        )

        self.assertNotEqual(0, result.returncode)
        self.assertIn("already in use by a local service, including Docker", message)

    def test_free_port_passes_dsm_and_socket_checks(self):
        result, message = self.run_preinst(
            3081,
            servicetool_output="IsConflict: false Port: 3081 Protocol: tcp ServiceName: (null)",
            ss_output="LISTEN 0 128 127.0.0.1:39999 0.0.0.0:*",
        )

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", message)

    def test_protocol_file_writer_tracks_selected_port(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            protocol_path = Path(temp_dir) / "port_conf" / "homegallery.sc"
            command = (
                '. "$1"; write_port_protocol "$2" "$3"'
            )
            result = subprocess.run(
                ["sh", "-c", command, "sh", str(PORT_CHECK_PATH), "43123", str(protocol_path)],
                text=True,
                capture_output=True,
                check=False,
            )

            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn('dst.ports="43123/tcp"', protocol_path.read_text(encoding="utf-8"))


class NativePackageBindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        old_auth_mode = os.environ.get("AUTH_MODE")
        os.environ["AUTH_MODE"] = "dsm"
        import app
        cls.app = app
        if old_auth_mode is None:
            os.environ.pop("AUTH_MODE", None)
        else:
            os.environ["AUTH_MODE"] = old_auth_mode

    def test_native_package_configuration_rejects_non_loopback_bind(self):
        app = self.app
        names = (
            "AUTH_MODE",
            "HOME_GALLERY_CONFIG_FILE",
            "HOME_GALLERY_DSM_UI_CONFIG",
            "HOME_GALLERY_LAUNCH_URL",
            "HOME_GALLERY_BIND_ADDRESS",
            "SYNOLOGY_URL",
            "SYNOLOGY_API_URL",
            "SYNOLOGY_VERIFY_TLS",
            "PORT",
        )
        old_environment = {name: os.environ.get(name) for name in names}
        old_auth_mode = app.AUTH_MODE
        old_port = app.PORT
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            os.environ.update({
                "AUTH_MODE": "dsm",
                "HOME_GALLERY_CONFIG_FILE": str(root / "config.json"),
                "HOME_GALLERY_DSM_UI_CONFIG": str(root / "ui" / "config"),
                "HOME_GALLERY_LAUNCH_URL": "https://nas.example.test:7443",
                "HOME_GALLERY_BIND_ADDRESS": "0.0.0.0",
                "SYNOLOGY_URL": "https://nas.example.test:5001",
                "SYNOLOGY_API_URL": "",
                "SYNOLOGY_VERIFY_TLS": "true",
                "PORT": "3081",
            })
            app.AUTH_MODE = "dsm"
            app.PORT = 3081
            try:
                with self.assertRaisesRegex(RuntimeError, "must bind to 127.0.0.1"):
                    app.write_package_configuration()
            finally:
                app.AUTH_MODE = old_auth_mode
                app.PORT = old_port
                for name, value in old_environment.items():
                    if value is None:
                        os.environ.pop(name, None)
                    else:
                        os.environ[name] = value

    def test_bind_failure_exits_cleanly(self):
        app = self.app
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            app, "DATA", Path(temp_dir)
        ), patch.object(app, "validate_auth_configuration"), patch.object(
            app, "ThreadingHTTPServer", side_effect=OSError("Address already in use")
        ):
            with self.assertRaises(SystemExit) as raised:
                app.run_server()

        self.assertEqual(1, raised.exception.code)


if __name__ == "__main__":
    unittest.main()
