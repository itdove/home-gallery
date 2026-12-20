import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, call


_old_environment = {
    key: os.environ.get(key)
    for key in ("AUTH_MODE", "SYNOLOGY_URL", "SYNOLOGY_API_PREFIX")
}
os.environ["AUTH_MODE"] = "dsm"
os.environ["SYNOLOGY_URL"] = "https://nas.example.test:5001"
os.environ["SYNOLOGY_API_PREFIX"] = "/webapi"
import app
for _key, _value in _old_environment.items():
    if _value is None:
        os.environ.pop(_key, None)
    else:
        os.environ[_key] = _value


class NativePhotoSourceTests(unittest.TestCase):
    device_id = "0123456789abcdef0123456789abcdef"

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        app.DATA = root
        app.DEVICES_DIR = root / "devices"
        app.DEVICE_MIGRATION_FILE = root / "device_profiles_migrated"
        old_url = os.environ.get("SYNOLOGY_URL")
        os.environ["SYNOLOGY_URL"] = "https://nas.example.test:5001"
        try:
            self.client = app.SynologyPhotos()
        finally:
            if old_url is None:
                os.environ.pop("SYNOLOGY_URL", None)
            else:
                os.environ["SYNOLOGY_URL"] = old_url
        self.client.auth_mode = "dsm"
        self.client._items_cache = {}
        self.client._cache_lock = threading.RLock()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_directory_list_and_selection_are_validated_and_persisted(self):
        self.client._api = Mock(return_value={"list": [
            {"id": 23, "name": "Family photos", "item_count": 8},
            {"id": "../invalid", "name": "Ignored"},
        ]})

        folders = self.client.list_folders("0")
        self.assertEqual([{"id": "23", "name": "Family photos", "parent_id": "0",
                           "item_count": 8}], folders)
        self.client._api.assert_called_once_with("SYNO.Foto.Browse.Folder", "list", {
            "id": "0",
            "offset": 0,
            "limit": 1000,
            "sort_by": '"filename"',
            "sort_direction": '"asc"',
        })

        selected = self.client.save_folder("23", "0", self.device_id, [
            {"id": "0", "name": "Personal Photos"},
            {"id": "23", "name": "Family photos"},
        ])
        self.assertEqual("folder", selected["type"])
        self.assertEqual("23", selected["id"])
        self.assertEqual(selected, self.client.selected_source(self.device_id))
        self.assertNotIn(self.device_id, self.client._items_cache)

    def test_cannot_save_directory_not_returned_by_accessible_parent(self):
        self.client._api = Mock(return_value={"list": []})
        with self.assertRaisesRegex(ValueError, "not available"):
            self.client.save_folder("987", "0", self.device_id)

    def test_dsm_defaults_to_signed_in_users_personal_photos(self):
        selected = self.client.selected_source(self.device_id)
        self.assertEqual({
            "type": "folder",
            "id": "0",
            "name": "Personal Photos",
            "parent_id": "0",
            "path": [{"id": "0", "name": "Personal Photos"}],
        }, selected)
        self.assertFalse(
            (app.device_directory(self.device_id) / "photo_source.json").exists()
        )

    def test_dsm_saved_album_overrides_personal_photos_default(self):
        album = {"id": "42", "name": "Trip", "scope": "personal"}
        app.write_device_json(self.device_id, "album_selection.json", album)
        self.assertEqual({"type": "album", **album},
                         self.client.selected_source(self.device_id))

    def test_shared_album_uses_passphrase_for_item_listing(self):
        self.client._api = Mock(side_effect=[
            {"list": []},
            {"list": [{
                "id": 42,
                "name": "Shared trip",
                "item_count": 1,
                "sharing_info": {"passphrase": "shared-passphrase"},
            }]},
            {"list": [{
                "id": 456,
                "type": "photo",
                "filename": "shared.jpg",
                "additional": {"thumbnail": {
                    "unit_id": 456,
                    "cache_key": "shared-key",
                    "xl": "ready",
                }},
            }]},
        ])

        selected = self.client.save_album("42", "shared_with_me", self.device_id)
        photos = self.client.album_items(self.device_id)

        self.assertEqual("shared-passphrase", selected["passphrase"])
        self.assertEqual("shared.jpg", photos[0]["filename"])
        shared_call = self.client._api.call_args_list[1]
        self.assertEqual(
            ("SYNO.Foto.Sharing.Misc", "list_shared_with_me_album"),
            shared_call.args[:2],
        )
        self.assertEqual(
            '["sharing_info"]',
            shared_call.args[2]["additional"],
        )
        item_fields = self.client._api.call_args_list[2].args[2]
        self.assertEqual("shared-passphrase", item_fields["passphrase"])
        self.assertNotIn("album_id", item_fields)

    def test_existing_shared_album_selection_refreshes_missing_passphrase(self):
        app.write_device_json(self.device_id, "album_selection.json", {
            "id": "42",
            "name": "Shared trip",
            "scope": "shared_with_me",
        })
        self.client._api = Mock(side_effect=[
            {"list": []},
            {"list": [{
                "id": 42,
                "name": "Shared trip",
                "item_count": 1,
                "passphrase": "shared-passphrase",
            }]},
        ])

        selected = self.client.selected_source(self.device_id)

        self.assertEqual("shared-passphrase", selected["passphrase"])
        persisted = app.read_device_json(self.device_id, "album_selection.json")
        self.assertEqual("shared-passphrase", persisted["passphrase"])

    def test_docker_missing_album_keeps_album_specific_error(self):
        self.client.auth_mode = "none"
        with self.assertRaisesRegex(
            RuntimeError,
            "Choose an album in Home Gallery settings",
        ):
            self.client.selected_source(self.device_id)

    def test_directory_selection_rejects_mismatched_breadcrumbs(self):
        self.client._api = Mock(return_value={"list": [
            {"id": 23, "name": "Family photos"},
        ]})
        with self.assertRaisesRegex(ValueError, "path does not match"):
            self.client.save_folder("23", "0", self.device_id, [
                {"id": "0", "name": "Personal Photos"},
                {"id": "different-parent", "name": "Other"},
                {"id": "23", "name": "Family photos"},
            ])

    def test_file_station_root_lists_only_top_level_shared_folders(self):
        self.client._api = Mock(return_value={"shares": [
            {"name": "photo", "path": "/photo", "isdir": True},
            {"name": "home", "path": "/home", "isdir": True},
            {"name": "not-a-share", "path": "/photo/nested", "isdir": True},
            {"name": "not-a-directory", "path": "/file.jpg", "isdir": False},
        ]})

        entries = self.client.list_file_station()

        self.assertEqual([
            {"name": "home", "path": "/home", "is_dir": True},
            {"name": "photo", "path": "/photo", "is_dir": True},
        ], entries)
        self.client._api.assert_called_once_with("SYNO.FileStation.List", "list_share", {
            "offset": 0,
            "limit": 1000,
            "sort_by": '"name"',
            "sort_direction": '"asc"',
        })

    def test_file_station_directory_filters_to_browser_image_types(self):
        self.client._api = Mock(return_value={"files": [
            {"name": "Albums", "path": "/photo/Albums", "isdir": True},
            {"name": "family.JPG", "path": "/photo/family.JPG", "isdir": False},
            {"name": "scan.webp", "path": "/photo/scan.webp", "isdir": False},
            {"name": "camera.heic", "path": "/photo/camera.heic", "isdir": False},
            {"name": "clip.mp4", "path": "/photo/clip.mp4", "isdir": False},
            {"name": "escape.png", "path": "/photo/../escape.png", "isdir": False},
        ]})

        entries = self.client.list_file_station("/photo")

        self.assertEqual([
            {"name": "Albums", "path": "/photo/Albums", "is_dir": True},
            {"name": "family.JPG", "path": "/photo/family.JPG", "is_dir": False, "size": None},
            {"name": "scan.webp", "path": "/photo/scan.webp", "is_dir": False, "size": None},
        ], entries)
        self.client._api.assert_called_once_with("SYNO.FileStation.List", "list", {
            "folder_path": '"/photo"',
            "offset": 0,
            "limit": 1000,
            "sort_by": '"name"',
            "sort_direction": '"asc"',
            "filetype": '"all"',
        })

    def test_file_station_path_rejects_traversal(self):
        for path in ("relative/path", "/photo/../homes", "//photo", "/photo//nested"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "Invalid shared-folder path"):
                self.client.validate_file_station_path(path)

    def test_file_station_directory_selection_requires_accessible_parent_entry(self):
        self.client.list_file_station = Mock(side_effect=[[
            {"name": "Family", "path": "/photo/Family", "is_dir": True},
        ], []])

        selected = self.client.save_file_station_folder("/photo/Family", self.device_id)

        self.assertEqual({
            "type": "filesystem",
            "path": "/photo/Family",
            "name": "Family",
            "include_subdirectories": True,
        }, selected)
        self.assertEqual(selected, self.client.selected_source(self.device_id))
        self.assertEqual("/photo/Family", app.read_device_json(
            self.device_id, "photo_source.json",
        )["path"])
        self.assertEqual(
            [call("/photo"), call("/photo/Family")],
            self.client.list_file_station.call_args_list,
        )
        self.assertNotIn(self.device_id, self.client._items_cache)

    def test_file_station_directory_selection_persists_recursion_and_refreshes_cache(self):
        self.client.list_file_station = Mock(side_effect=[[
            {"name": "Family", "path": "/photo/Family", "is_dir": True},
        ], []])
        self.client._items_cache[self.device_id] = {"items": ["stale"]}

        selected = self.client.save_file_station_folder(
            "/photo/Family", self.device_id, include_subdirectories=False,
        )

        self.assertFalse(selected["include_subdirectories"])
        self.assertFalse(self.client.selected_source(self.device_id)["include_subdirectories"])
        self.assertEqual(False, app.read_device_json(
            self.device_id, "photo_source.json",
        )["include_subdirectories"])
        self.assertNotIn(self.device_id, self.client._items_cache)

    def test_file_station_directory_selection_rejects_unlisted_directory(self):
        self.client.list_file_station = Mock(return_value=[])
        with self.assertRaisesRegex(ValueError, "not available"):
            self.client.save_file_station_folder("/photo/private", self.device_id)

    def test_dsm_api_requires_https_same_host_or_loopback_http(self):
        names = (
            "SYNOLOGY_URL",
            "SYNOLOGY_API_URL",
            "SYNOLOGY_API_PREFIX",
            "SYNOLOGY_VERIFY_TLS",
            "HOME_GALLERY_LAUNCH_URL",
            "HOME_GALLERY_BIND_ADDRESS",
        )
        original = {name: os.environ.get(name) for name in names}
        os.environ.update({
            "SYNOLOGY_URL": "https://nas.example.test:5001",
            "SYNOLOGY_API_URL": "http://127.0.0.1:5000",
            "SYNOLOGY_API_PREFIX": "/webapi",
            "SYNOLOGY_VERIFY_TLS": "true",
            "HOME_GALLERY_LAUNCH_URL": "https://nas.example.test:7443",
            "HOME_GALLERY_BIND_ADDRESS": "127.0.0.1",
        })
        try:
            app.validate_auth_configuration()
            os.environ["SYNOLOGY_API_URL"] = "https://nas.example.test:5001"
            app.validate_auth_configuration()
            os.environ["SYNOLOGY_API_URL"] = "https://photos.example.test:5001"
            with self.assertRaisesRegex(RuntimeError, "same hostname as DSM"):
                app.validate_auth_configuration()
            os.environ["SYNOLOGY_API_URL"] = "http://192.0.2.1:5000"
            with self.assertRaisesRegex(RuntimeError, "local DSM Photos API"):
                app.validate_auth_configuration()
        finally:
            for name, value in original.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value

    def test_package_upgrade_environment_can_replace_saved_shortcut_url(self):
        names = (
            "HOME_GALLERY_CONFIG_FILE",
            "HOME_GALLERY_LAUNCH_URL",
            "SYNOLOGY_URL",
            "SYNOLOGY_API_URL",
        )
        original = {name: os.environ.get(name) for name in names}
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            config_path.write_text(json.dumps({
                "HOME_GALLERY_LAUNCH_URL": "https://nas.example.test",
                "SYNOLOGY_URL": "https://nas.example.test:5001",
                "SYNOLOGY_API_URL": "http://127.0.0.1:5000",
            }), encoding="utf-8")
            os.environ.update({
                "HOME_GALLERY_CONFIG_FILE": str(config_path),
                "HOME_GALLERY_LAUNCH_URL": "https://nas.example.test:7443",
                "SYNOLOGY_URL": "https://nas.example.test:5001",
                "SYNOLOGY_API_URL": "",
            })
            try:
                app.load_package_config()
                self.assertEqual(
                    "https://nas.example.test:7443",
                    os.environ["HOME_GALLERY_LAUNCH_URL"],
                )
                self.assertEqual("", os.environ["SYNOLOGY_API_URL"])
            finally:
                for name, value in original.items():
                    if value is None:
                        os.environ.pop(name, None)
                    else:
                            os.environ[name] = value

    def test_empty_native_api_override_falls_back_to_dsm_https_hostname(self):
        names = ("SYNOLOGY_URL", "SYNOLOGY_API_URL", "SYNOLOGY_API_PREFIX")
        original = {name: os.environ.get(name) for name in names}
        os.environ.update({
            "SYNOLOGY_URL": "https://nas.example.test:5001",
            "SYNOLOGY_API_URL": "",
            "SYNOLOGY_API_PREFIX": "/webapi",
        })
        try:
            client = app.SynologyPhotos(dsm_cookie="session-token")
            request = client.session.prepare_request(app.requests.Request(
                "GET", client._url("entry.cgi"),
            ))
        finally:
            for name, value in original.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value

        self.assertEqual("https://nas.example.test:5001", client.base)
        self.assertEqual(
            "https://nas.example.test:5001/webapi/entry.cgi",
            request.url,
        )
        self.assertIn("id=session-token", request.headers["Cookie"])

    def test_dsm_failure_diagnostic_logs_only_safe_api_reason(self):
        self.assertEqual(
            "Synology API returned error code 1056",
            app.safe_dsm_auth_failure_reason(
                RuntimeError("Synology API returned error code 1056"),
            ),
        )
        self.assertEqual(
            "RuntimeError",
            app.safe_dsm_auth_failure_reason(
                RuntimeError("request contained id=private-session-token"),
            ),
        )
        self.assertEqual(
            "Synology API SYNO.API.Auth.token returned error code 400",
            app.safe_dsm_auth_failure_reason(
                RuntimeError(
                    "Synology API SYNO.API.Auth.token returned error code 400"
                ),
            ),
        )

    def test_dsm_token_is_requested_from_documented_entry_endpoint(self):
        old_url = os.environ.get("SYNOLOGY_URL")
        old_api_url = os.environ.get("SYNOLOGY_API_URL")
        old_prefix = os.environ.get("SYNOLOGY_API_PREFIX")
        os.environ["SYNOLOGY_URL"] = "https://nas.example.test:5001"
        os.environ["SYNOLOGY_API_URL"] = "http://127.0.0.1:5000"
        os.environ["SYNOLOGY_API_PREFIX"] = "/webapi"
        try:
            client = app.SynologyPhotos(dsm_cookie="session-token")
            client._request_json = Mock(return_value={"synotoken": "csrf-token"})
            client._refresh_dsm_token()
        finally:
            if old_url is None:
                os.environ.pop("SYNOLOGY_URL", None)
            else:
                os.environ["SYNOLOGY_URL"] = old_url
            if old_api_url is None:
                os.environ.pop("SYNOLOGY_API_URL", None)
            else:
                os.environ["SYNOLOGY_API_URL"] = old_api_url
            if old_prefix is None:
                os.environ.pop("SYNOLOGY_API_PREFIX", None)
            else:
                os.environ["SYNOLOGY_API_PREFIX"] = old_prefix

        args, kwargs = client._request_json.call_args
        self.assertEqual("http://127.0.0.1:5000/webapi/entry.cgi", args[0])
        self.assertEqual("SYNO.API.Auth", kwargs["params"]["api"])
        self.assertEqual("token", kwargs["params"]["method"])
        self.assertEqual(("SYNO.API.Auth", "token"), kwargs["api_context"])
        self.assertEqual("csrf-token", client.synotoken)

    def test_dsm_logout_invalidates_webui_session(self):
        self.client.dsm_cookie = "session-cookie"
        self.client._request_json = Mock(return_value={})

        self.client.logout_dsm_session()

        self.client._request_json.assert_called_once()
        kwargs = self.client._request_json.call_args.kwargs
        self.assertEqual("SYNO.API.Auth", kwargs["data"]["api"])
        self.assertEqual("logout", kwargs["data"]["method"])
        self.assertEqual("webui", kwargs["data"]["session"])
        self.assertIsNone(self.client.dsm_cookie)

    def test_synology_api_requests_send_same_origin_referer(self):
        response = Mock()
        response.status_code = 200
        response.json.return_value = {"success": True, "data": {"synotoken": "csrf"}}
        self.client.session.get = Mock(return_value=response)

        self.client._request_json(
            self.client._url("entry.cgi"),
            params={"api": "SYNO.API.Auth", "version": 6, "method": "token"},
        )

        kwargs = self.client.session.get.call_args.kwargs
        self.assertEqual(
            "https://nas.example.test:5001/",
            kwargs["headers"]["Referer"],
        )

    def test_dsm_cookie_is_forwarded_to_loopback_api_endpoint(self):
        old_url = os.environ.get("SYNOLOGY_URL")
        old_api_url = os.environ.get("SYNOLOGY_API_URL")
        os.environ["SYNOLOGY_URL"] = "https://nas.example.test:5001"
        os.environ["SYNOLOGY_API_URL"] = "http://127.0.0.1:5000"
        try:
            client = app.SynologyPhotos(dsm_cookie="session-token")
        finally:
            if old_url is None:
                os.environ.pop("SYNOLOGY_URL", None)
            else:
                os.environ["SYNOLOGY_URL"] = old_url
            if old_api_url is None:
                os.environ.pop("SYNOLOGY_API_URL", None)
            else:
                os.environ["SYNOLOGY_API_URL"] = old_api_url

        request = client.session.prepare_request(app.requests.Request(
            "GET", client.base + "/webapi/query.cgi",
        ))
        self.assertEqual("http://127.0.0.1:5000", client.base)
        self.assertIn("id=session-token", request.headers["Cookie"])

    def test_missing_dsm_cookie_redirects_to_dsm_sign_in(self):
        old_url = os.environ.get("SYNOLOGY_URL")
        os.environ["SYNOLOGY_URL"] = "https://nas.example.test:5001"
        handler = object.__new__(app.Handler)
        handler._current_dsm_user = Mock(return_value=None)
        handler._dsm_auth_failure = "missing"
        handler._send = Mock(return_value=False)
        handler._redirect = Mock()
        try:
            result = handler._require_auth("/")
        finally:
            if old_url is None:
                os.environ.pop("SYNOLOGY_URL", None)
            else:
                os.environ["SYNOLOGY_URL"] = old_url

        self.assertFalse(result)
        handler._send.assert_not_called()
        handler._redirect.assert_called_once_with(
            "https://nas.example.test:5001/?launchApp=com.homegallery.native"
        )

    def test_invalid_dsm_cookie_redirects_to_dsm_sign_in(self):
        old_url = os.environ.get("SYNOLOGY_URL")
        os.environ["SYNOLOGY_URL"] = "https://nas.example.test:5001"
        handler = object.__new__(app.Handler)
        handler._current_dsm_user = Mock(return_value=None)
        handler._dsm_auth_failure = "invalid"
        handler._send = Mock(return_value=False)
        handler._redirect = Mock()
        try:
            result = handler._require_auth("/settings")
        finally:
            if old_url is None:
                os.environ.pop("SYNOLOGY_URL", None)
            else:
                os.environ["SYNOLOGY_URL"] = old_url

        self.assertFalse(result)
        handler._send.assert_not_called()
        handler._redirect.assert_called_once_with(
            "https://nas.example.test:5001/?launchApp=com.homegallery.native"
        )

    def test_folder_photo_query_uses_selected_directory_recursively(self):
        app.write_device_json(self.device_id, "photo_source.json", {
            "type": "folder",
            "id": "23",
            "name": "Family photos",
            "parent_id": "0",
        })
        self.client._api = Mock(return_value={"list": [{
            "id": 456,
            "type": "photo",
            "filename": "photo.jpg",
            "additional": {
                "thumbnail": {
                    "unit_id": 456,
                    "cache_key": "thumb-key",
                    "xl": "ready",
                },
            },
        }]})

        photos = self.client.album_items(self.device_id)

        self.assertEqual("456", photos[0]["item_id"])
        self.client._api.assert_called_once()
        api_name, method, fields = self.client._api.call_args.args
        self.assertEqual(("SYNO.Foto.Browse.Item", "list"), (api_name, method))
        self.assertEqual("23", fields["folder_id"])
        self.assertTrue(fields["recursive"])

    def test_photo_source_diagnostics_explain_thumbnail_filtering(self):
        app.write_device_json(self.device_id, "photo_source.json", {
            "type": "folder",
            "id": "23",
            "name": "Family photos",
            "parent_id": "0",
        })
        self.client._api = Mock(return_value={"list": [
            {
                "id": 456,
                "type": "photo",
                "filename": "ready.jpg",
                "additional": {"thumbnail": {
                    "unit_id": 456, "cache_key": "ready-key", "xl": "ready",
                }},
            },
            {
                "id": 457,
                "type": "photo",
                "filename": "processing.jpg",
                "additional": {"thumbnail": {
                    "unit_id": 457, "cache_key": "processing-key", "xl": "processing",
                }},
            },
            {
                "id": 458,
                "type": "photo",
                "filename": "missing.jpg",
                "additional": {"thumbnail": {}},
            },
            {
                "id": 460,
                "type": "live",
                "filename": "live-photo.heic",
                "additional": {"thumbnail": {
                    "unit_id": 460, "cache_key": "live-key", "xl": "ready",
                }},
            },
            {"id": 459, "type": "video", "filename": "clip.mp4"},
        ]})

        photos = self.client.album_items(self.device_id)

        self.assertEqual(
            ["ready.jpg", "live-photo.heic"],
            [photo["filename"] for photo in photos],
        )
        self.assertEqual({
            "photo_item_count": 4,
            "live_photo_item_count": 1,
            "displayable_photo_count": 2,
            "missing_thumbnail_metadata_count": 1,
            "xl_thumbnail_not_ready_count": 1,
            "item_limit_reached": False,
        }, self.client.album_items_diagnostics(self.device_id))

    def test_default_personal_photos_query_uses_root_recursively(self):
        self.client._api = Mock(return_value={"list": [{
            "id": 456,
            "type": "photo",
            "filename": "photo.jpg",
            "additional": {
                "thumbnail": {
                    "unit_id": 456,
                    "cache_key": "thumb-key",
                    "xl": "ready",
                },
            },
        }]})

        photos = self.client.album_items(self.device_id)

        self.assertEqual("456", photos[0]["item_id"])
        api_name, method, fields = self.client._api.call_args.args
        self.assertEqual(("SYNO.Foto.Browse.Item", "list"), (api_name, method))
        self.assertEqual("0", fields["folder_id"])
        self.assertTrue(fields["recursive"])

    def test_file_station_slideshow_recursively_lists_browser_images(self):
        app.write_device_json(self.device_id, "photo_source.json", {
            "type": "filesystem",
            "path": "/photo",
            "name": "photo",
        })
        self.client.list_file_station = Mock(side_effect=[
            [
                {"name": "2020", "path": "/photo/2020", "is_dir": True},
                {"name": "family.jpg", "path": "/photo/family.jpg", "is_dir": False},
            ],
            [
                {"name": "scan.png", "path": "/photo/2020/scan.png", "is_dir": False},
            ],
        ])

        photos = self.client.album_items(self.device_id)

        self.assertEqual(["family.jpg", "scan.png"],
                         [photo["filename"] for photo in photos])
        self.assertEqual(2, self.client.album_items_diagnostics(
            self.device_id,
        )["image_count"])
        self.assertTrue(self.client.album_items_diagnostics(
            self.device_id,
        )["include_subdirectories"])
        self.assertEqual(["/photo", "/photo/2020"],
                         [call.args[0] for call in self.client.list_file_station.call_args_list])

    def test_file_station_slideshow_can_list_only_direct_images(self):
        app.write_device_json(self.device_id, "photo_source.json", {
            "type": "filesystem",
            "path": "/photo",
            "name": "photo",
            "include_subdirectories": False,
        })
        self.client.list_file_station = Mock(return_value=[
            {"name": "2020", "path": "/photo/2020", "is_dir": True},
            {"name": "family.jpg", "path": "/photo/family.jpg", "is_dir": False},
        ])

        photos = self.client.album_items(self.device_id)

        self.assertEqual(["family.jpg"], [photo["filename"] for photo in photos])
        self.assertEqual({
            "source_type": "filesystem",
            "image_count": 1,
            "directory_count": 1,
            "scanned_entry_count": 2,
            "item_limit_reached": False,
            "include_subdirectories": False,
        }, self.client.album_items_diagnostics(self.device_id))
        self.client.list_file_station.assert_called_once_with("/photo")

    def test_file_station_image_is_downloaded_as_original_browser_mime(self):
        app.write_device_json(self.device_id, "photo_source.json", {
            "type": "filesystem",
            "path": "/photo",
            "name": "photo",
        })
        self.client.list_file_station = Mock(return_value=[
            {"name": "family.webp", "path": "/photo/family.webp", "is_dir": False},
        ])
        self.client.api_info = {
            "SYNO.FileStation.Download": {"path": "entry.cgi", "maxVersion": 2},
        }
        self.client.synotoken = "safe-token"
        response = Mock()
        response.status_code = 200
        response.headers = {"Content-Type": "image/webp", "Content-Length": "4"}
        response.content = b"webp"
        self.client.session.get = Mock(return_value=response)

        photo = self.client.album_items(self.device_id)[0]
        body, mime = self.client.thumbnail(
            photo["id"], photo["cache_key"], self.device_id,
        )

        self.assertEqual((b"webp", "image/webp"), (body, mime))
        request_url, = self.client.session.get.call_args.args
        self.assertEqual(self.client._url("entry.cgi"), request_url)
        params = self.client.session.get.call_args.kwargs["params"]
        self.assertEqual('["/photo/family.webp"]', params["path"])
        self.assertEqual('"open"', params["mode"])
        self.assertEqual("safe-token", params["SynoToken"])
        response.close.assert_called_once()

    def test_file_station_image_refreshes_expired_dsm_token_once(self):
        self.client.api_info = {
            "SYNO.FileStation.Download": {"path": "entry.cgi", "maxVersion": 2},
        }
        self.client.synotoken = "expired-token"
        expired = Mock()
        expired.status_code = 200
        expired.headers = {"Content-Type": "application/json"}
        expired.json.return_value = {
            "success": False,
            "error": {"code": 119},
        }
        good = Mock()
        good.status_code = 200
        good.headers = {"Content-Type": "image/jpeg", "Content-Length": "4"}
        good.content = b"jpeg"
        self.client.session.get = Mock(side_effect=[expired, good])

        def refresh_token():
            self.client.synotoken = "fresh-token"
        self.client._refresh_dsm_token = Mock(side_effect=refresh_token)

        self.assertEqual((b"jpeg", "image/jpeg"),
                         self.client.file_station_image("/photo/family.jpg"))

        self.client._refresh_dsm_token.assert_called_once_with()
        self.assertEqual("expired-token",
                         self.client.session.get.call_args_list[0].kwargs["params"]["SynoToken"])
        self.assertEqual("fresh-token",
                         self.client.session.get.call_args_list[1].kwargs["params"]["SynoToken"])
        expired.close.assert_called_once()
        good.close.assert_called_once()

    def test_album_selection_remains_the_docker_default(self):
        self.client.auth_mode = "none"
        self.client._api = Mock(side_effect=[
            {"list": [{"id": 4, "name": "Personal album"}]},
            {"list": []},
        ])

        selected = self.client.save_album("4", "personal", self.device_id)

        self.assertEqual("Personal album", selected["name"])
        self.assertFalse((app.device_directory(self.device_id) / "photo_source.json").exists())
        self.assertEqual(selected, self.client.selected_album(self.device_id))


if __name__ == "__main__":
    unittest.main()
