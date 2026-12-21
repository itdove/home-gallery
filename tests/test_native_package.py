import ipaddress
import json
import os
import shutil
import subprocess  # nosec B404
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
RESOURCE_PATH = ROOT / "skp" / "home-gallery" / "conf" / "resource"
PROTOCOL_PATH = ROOT / "skp" / "home-gallery" / "port_conf" / "homegallery.sc"
PORT_CHECK_PATH = ROOT / "skp" / "home-gallery" / "scripts" / "port-check"
PREINST_PATH = ROOT / "skp" / "home-gallery" / "scripts" / "preinst"
START_STATUS_PATH = ROOT / "skp" / "home-gallery" / "scripts" / "start-stop-status"
UI_CONFIG_PATH = ROOT / "skp" / "home-gallery" / "ui" / "config"
SHELL = shutil.which("sh") or "/bin/sh"
REJECTED_BIND_ADDRESS = str(ipaddress.IPv4Address(0))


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

    def test_desktop_settings_shortcut_is_administrator_only(self):
        ui_config = json.loads(UI_CONFIG_PATH.read_text(encoding="utf-8"))
        settings = ui_config[".url"]["com.homegallery.native.settings"]
        launcher = ui_config[".url"]["com.homegallery.native"]

        self.assertFalse(settings["allUsers"])
        self.assertTrue(settings["url"].endswith("/package-settings"))
        self.assertEqual("images/homegallery-{0}.png", launcher["icon"])
        self.assertEqual("images/homegallery-{0}.png", settings["icon"])

    def test_start_script_applies_root_owned_configuration_before_launch(self):
        script = START_STATUS_PATH.read_text(encoding="utf-8")

        self.assertIn("port_conflict_check", script)
        self.assertIn("write_port_protocol", script)
        self.assertIn("--sync-package-ui", script)
        self.assertIn('HOME_GALLERY_DSM_UI_CONFIG="${pkgdest}/ui/config"', script)

    def test_start_script_loads_helpers_from_the_installed_script_directory(self):
        script = START_STATUS_PATH.read_text(encoding="utf-8")

        self.assertIn('script_dir=$(CDPATH= cd -- "$(dirname "$0")" && pwd)', script)
        self.assertIn('port_script="${script_dir}/port-check"', script)
        self.assertNotIn('port_script="${pkgdest}/scripts/port-check"', script)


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
            # The command and every argument are fixed repository paths.
            result = subprocess.run(  # nosec B603
                [SHELL, str(PREINST_PATH)],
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
            # The shell snippet and every argument are fixed test values.
            result = subprocess.run(  # nosec B603
                [SHELL, "-c", command, "sh", str(PORT_CHECK_PATH), "43123", str(protocol_path)],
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
                "HOME_GALLERY_BIND_ADDRESS": REJECTED_BIND_ADDRESS,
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
        ) as server_mock:
            with self.assertRaises(SystemExit) as raised:
                app.run_server()

        self.assertEqual(1, raised.exception.code)
        self.assertEqual(("127.0.0.1", 8080), server_mock.call_args.args[0])

    def test_package_settings_update_package_config_and_desktop_shortcut(self):
        app = self.app
        names = ("AUTH_MODE", "HOME_GALLERY_CONFIG_FILE", "HOME_GALLERY_DSM_UI_CONFIG")
        old_environment = {name: os.environ.get(name) for name in names}
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config_path = root / "config.json"
            ui_path = root / "ui" / "config"
            config_path.write_text(json.dumps({
                "AUTH_MODE": "dsm",
                "HOME_GALLERY_BIND_ADDRESS": "127.0.0.1",
                "HOME_GALLERY_LAUNCH_URL": "https://old.example.test:7443",
                "PORT": "3081",
                "SYNOLOGY_API_URL": "",
                "SYNOLOGY_URL": "https://old.example.test:5001",
            }), encoding="utf-8")
            os.environ.update({
                "AUTH_MODE": "dsm",
                "HOME_GALLERY_CONFIG_FILE": str(config_path),
                "HOME_GALLERY_DSM_UI_CONFIG": str(ui_path),
            })
            old_auth_mode = app.AUTH_MODE
            app.AUTH_MODE = "dsm"
            try:
                result = app.save_package_settings("https://old.example.test:8443", "3081")
            finally:
                app.AUTH_MODE = old_auth_mode
                for name, value in old_environment.items():
                    if value is None:
                        os.environ.pop(name, None)
                    else:
                        os.environ[name] = value

            saved = json.loads(config_path.read_text(encoding="utf-8"))
            shortcut = json.loads(ui_path.read_text(encoding="utf-8"))
            self.assertTrue(result["restart_required"])
            self.assertEqual("https://old.example.test:8443", saved["HOME_GALLERY_LAUNCH_URL"])
            self.assertEqual("https://old.example.test:5001", saved["SYNOLOGY_URL"])
            self.assertEqual("127.0.0.1", saved["HOME_GALLERY_BIND_ADDRESS"])
            self.assertEqual("https://old.example.test:8443", shortcut[".url"]["com.homegallery.native"]["url"])
            self.assertFalse(shortcut[".url"]["com.homegallery.native.settings"]["allUsers"])
            self.assertFalse((root / "data").exists())

    def test_package_settings_reject_invalid_and_busy_port(self):
        app = self.app
        names = ("AUTH_MODE", "HOME_GALLERY_CONFIG_FILE", "HOME_GALLERY_DSM_UI_CONFIG")
        old_environment = {name: os.environ.get(name) for name in names}
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config_path = root / "config.json"
            config_path.write_text(json.dumps({
                "AUTH_MODE": "dsm",
                "HOME_GALLERY_BIND_ADDRESS": REJECTED_BIND_ADDRESS,
                "HOME_GALLERY_LAUNCH_URL": "https://old.example.test:7443",
                "PORT": "3081",
                "SYNOLOGY_API_URL": "",
                "SYNOLOGY_URL": "https://old.example.test:5001",
            }), encoding="utf-8")
            os.environ.update({
                "AUTH_MODE": "dsm",
                "HOME_GALLERY_CONFIG_FILE": str(config_path),
                "HOME_GALLERY_DSM_UI_CONFIG": str(root / "ui" / "config"),
            })
            old_auth_mode = app.AUTH_MODE
            app.AUTH_MODE = "dsm"
            try:
                with patch.object(app, "package_port_available", return_value=False):
                    with self.assertRaisesRegex(ValueError, "already in use"):
                        app.save_package_settings("https://old.example.test:8443", "43123")
                with self.assertRaisesRegex(ValueError, "HTTPS hostname"):
                    app.save_package_settings("http://new.example.test:8443", "3081")
            finally:
                app.AUTH_MODE = old_auth_mode
                for name, value in old_environment.items():
                    if value is None:
                        os.environ.pop(name, None)
                    else:
                        os.environ[name] = value

    def test_current_user_is_admin_parses_dsm_group_responses(self):
        app = self.app
        client = object.__new__(app.SynologyPhotos)
        client.auth_mode = "dsm"
        client.dsm_cookie = "session"
        client._current_user = {"username": "alice", "uid": "1000"}
        client._api = lambda *args, **kwargs: {"users": [{"name": "alice", "groups": ["administrators"]}]}
        self.assertTrue(client.current_user_is_admin())

        client._api = lambda name, *args, **kwargs: (
            {"users": []}
            if name == "SYNO.Core.Group.Member"
            else {"users": [{"name": "alice", "groups": ["users"]}]}
        )
        self.assertFalse(client.current_user_is_admin())

        client._api = lambda *args, **kwargs: {
            "users": [{"name": "alice", "is_admin": 1, "groups": [{"name": "users"}]}]
        }
        self.assertTrue(client.current_user_is_admin())

    def test_package_settings_requires_dsm_session(self):
        app = self.app
        handler = object.__new__(app.Handler)
        handler.photos = type("Photos", (), {"current_user": lambda self: {"username": "alice"}})()
        responses = []
        handler._send = lambda status, *args, **kwargs: responses.append(status)
        old_auth_mode = app.AUTH_MODE
        app.AUTH_MODE = "dsm"
        try:
            self.assertTrue(handler._require_package_admin(api=True))
        finally:
            app.AUTH_MODE = old_auth_mode
        self.assertEqual([], responses)

        handler.photos = type("Photos", (), {"current_user": lambda self: (_ for _ in ()).throw(RuntimeError("no session"))})()
        app.AUTH_MODE = "dsm"
        try:
            self.assertFalse(handler._require_package_admin(api=True))
        finally:
            app.AUTH_MODE = old_auth_mode
        self.assertEqual([401], responses)


if __name__ == "__main__":
    unittest.main()
