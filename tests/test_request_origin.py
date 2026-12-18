import os
import unittest
from email.message import Message
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit


_old_environment = {
    key: os.environ.get(key)
    for key in ("AUTH_MODE", "OIDC_REDIRECT_URI")
}
os.environ["AUTH_MODE"] = "oidc"
os.environ["OIDC_REDIRECT_URI"] = "https://home-gallery.example.test/auth/callback"
import app
for _key, _value in _old_environment.items():
    if _value is None:
        os.environ.pop(_key, None)
    else:
        os.environ[_key] = _value


class SameOriginPostTests(unittest.TestCase):
    def setUp(self):
        self.old_auth_mode = app.AUTH_MODE
        self.old_redirect_uri = app.OIDC_REDIRECT_URI
        app.AUTH_MODE = "oidc"
        app.OIDC_REDIRECT_URI = "https://home-gallery.example.test/auth/callback"

    def tearDown(self):
        app.AUTH_MODE = self.old_auth_mode
        app.OIDC_REDIRECT_URI = self.old_redirect_uri

    def check_origin(self, headers):
        message = Message()
        for name, value in headers.items():
            message[name] = value
        handler = SimpleNamespace(headers=message)
        return app.Handler._same_origin_post(handler)

    def test_accepts_matching_origin(self):
        self.assertTrue(self.check_origin({
            "Origin": "https://home-gallery.example.test",
        }))

    def test_accepts_null_origin_with_same_origin_fetch_metadata(self):
        self.assertTrue(self.check_origin({
            "Origin": "null",
            "Sec-Fetch-Site": "same-origin",
            "Host": "home-gallery.example.test",
        }))

    def test_rejects_null_origin_without_same_origin_fetch_metadata(self):
        self.assertFalse(self.check_origin({
            "Origin": "null",
            "Sec-Fetch-Site": "cross-site",
            "Host": "home-gallery.example.test",
        }))

    def test_rejects_null_origin_for_another_host(self):
        self.assertFalse(self.check_origin({
            "Origin": "null",
            "Sec-Fetch-Site": "same-origin",
            "Host": "attacker.example.test",
        }))

    def test_rejects_mismatched_origin(self):
        self.assertFalse(self.check_origin({
            "Origin": "https://attacker.example.test",
        }))


class OIDCReauthenticationTests(unittest.TestCase):
    def setUp(self):
        self.old_values = {
            name: getattr(app, name)
            for name in ("OIDC_CLIENT_ID", "OIDC_REDIRECT_URI", "OIDC_SCOPES")
        }
        app.OIDC_CLIENT_ID = "gallery-client"
        app.OIDC_REDIRECT_URI = "https://home-gallery.example.test/auth/callback"
        app.OIDC_SCOPES = "openid"

    def tearDown(self):
        for name, value in self.old_values.items():
            setattr(app, name, value)

    def test_authorization_requests_fresh_authentication(self):
        metadata = {
            "authorization_endpoint": "https://sso.example.test/authorize",
        }
        with patch.object(app, "get_oidc_metadata", return_value=metadata):
            authorization_url, state = app.create_oidc_authorization()

        params = parse_qs(urlsplit(authorization_url).query)
        self.assertEqual(["login"], params["prompt"])
        self.assertEqual([app.OIDC_CLIENT_ID], params["client_id"])
        with app._auth_lock:
            app._pending_oidc_logins.pop(state, None)

    def test_logout_page_loads_synology_sso_logout_sdk(self):
        page = app.render_synology_logout_page({
            "authorization_endpoint": "https://sso.example.test/webman/sso/SSOOauth.cgi",
        }).decode("utf-8")

        self.assertIn(
            'src="https://sso.example.test/webman/sso/synoSSO-1.0.0.js"',
            page,
        )
        self.assertIn('data-app-id="gallery-client"', page)
        self.assertIn("window.SYNOSSO.logout(finish)", page)
        self.assertIn('href="/auth/login">Sign in again</a>', page)

    def test_logout_page_warns_when_provider_metadata_is_unavailable(self):
        page = app.render_synology_logout_page(None).decode("utf-8")

        self.assertNotIn("<script src=", page)
        self.assertIn("sign-out could not be confirmed", page)


class NewsPageSettingTests(unittest.TestCase):
    def test_default_news_page_is_reuters_world(self):
        with patch.dict(os.environ, {}, clear=True):
            settings = app.default_settings()

        self.assertEqual("https://www.reuters.com/world/", settings["NEWS_PAGE_URL"])

    def test_news_page_url_is_validated_and_saved(self):
        settings = app.validate_settings({
            "NEWS_PAGE_URL": "https://news.example.test/today",
        })

        self.assertEqual("https://news.example.test/today", settings["NEWS_PAGE_URL"])

    def test_news_page_url_rejects_embedded_credentials(self):
        with self.assertRaisesRegex(ValueError, "without embedded credentials"):
            app.validate_settings({
                "NEWS_PAGE_URL": "https://reader:secret@localhost/today",
            })


if __name__ == "__main__":
    unittest.main()
