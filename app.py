import base64
import hashlib
import hmac
import html
import json
import logging
import os
import posixpath
import re
import socket
import secrets
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, urlencode, urlsplit, urlunsplit

import jwt
import requests
import urllib3
from jwt import PyJWKClient
from jwt.exceptions import PyJWTError


ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
PACKAGE_SETTINGS_PATH = "/package-settings"
PACKAGE_SETTINGS_API_PATH = "/api/package-settings"
PACKAGE_URL_PATTERN = re.compile(r"^https://[A-Za-z0-9.-]+:[0-9]{1,5}$")
PACKAGE_CONFIG_ENV_KEYS = frozenset({
    "PORT",
    "HOME_GALLERY_BIND_ADDRESS",
    "HOME_GALLERY_LAUNCH_URL",
    "SYNOLOGY_URL",
    "SYNOLOGY_API_URL",
    "SYNOLOGY_API_PREFIX",
    "SYNOLOGY_USERNAME",
    "SYNOLOGY_PASSWORD",
    "SYNOLOGY_VERIFY_TLS",
    "SYNOLOGY_ALBUM_NAME",
    "SYNOLOGY_ALBUM_SCOPE",
    "AUTH_MODE",
    "AUTH_SESSION_SECONDS",
    "OIDC_DISCOVERY_URL",
    "OIDC_CLIENT_ID",
    "OIDC_CLIENT_SECRET",
    "OIDC_REDIRECT_URI",
    "OIDC_SCOPES",
    "OIDC_ALLOWED_USERS",
    "WEATHER_LATITUDE",
    "WEATHER_LONGITUDE",
    "WEATHER_LOCATION_LABEL",
    "WEATHER_TIMEZONE",
    "WEATHER_PAGE_URL",
    "NEWS_PAGE_URL",
    "WEATHER_GEOCODER_URL",
    "PHOTO_ROTATE_SECONDS",
    "PHOTO_IDLE_SECONDS",
    "WEATHER_ON_DEMAND_SECONDS",
    "PHOTO_REFRESH_SECONDS",
    "WEATHER_REFRESH_SECONDS",
    "LOG_LEVEL",
})


def read_package_configuration(path):
    try:
        config = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("Could not read the Home Gallery package configuration") from exc
    if not isinstance(config, dict):
        raise RuntimeError("Home Gallery package configuration must be a JSON object")
    for name, value in config.items():
        if name not in PACKAGE_CONFIG_ENV_KEYS or not isinstance(value, str):
            raise RuntimeError("Home Gallery package configuration has an unsupported setting")
    return config


def load_package_config():
    config_path = os.getenv("HOME_GALLERY_CONFIG_FILE", "").strip()
    if not config_path:
        return {}
    path = Path(config_path)
    if not path.is_file():
        return {}
    config = read_package_configuration(path)
    for name, value in config.items():
        os.environ.setdefault(name, value)
    return config


load_package_config()

DATA = Path(os.getenv("HOME_GALLERY_DATA_DIR", str(ROOT / "data"))).expanduser()
LOCATION_FILE = DATA / "location.json"
ALBUM_FILE = DATA / "album_selection.json"
SETTINGS_FILE = DATA / "settings.json"
CITY_CACHE_FILE = DATA / "city_cache.json"
DEVICES_DIR = DATA / "devices"
DEVICE_MIGRATION_FILE = DATA / "device_profiles_migrated"
DEVICE_COOKIE_NAME = "home_gallery_device"
DEVICE_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
CITY_CACHE_VERSION = 1
SUPPORTED_BROWSER_IMAGE_TYPES = {
    ".avif": "image/avif",
    ".apng": "image/apng",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
    ".jfif": "image/jpeg",
    ".jpe": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
MAX_FILE_STATION_ITEMS = 20000
MAX_FILE_STATION_DIRECTORIES = 2000
MAX_BROWSER_IMAGE_BYTES = 128 * 1024 * 1024
PORT = int(os.getenv("PORT", "8080"))
LOG = logging.getLogger("home-gallery")
_device_data_lock = threading.RLock()
AUTH_MODE = os.getenv("AUTH_MODE", "none").strip().lower()
OIDC_DISCOVERY_URL = os.getenv("OIDC_DISCOVERY_URL", "").strip()
OIDC_CLIENT_ID = os.getenv("OIDC_CLIENT_ID", "").strip()
OIDC_CLIENT_SECRET = os.getenv("OIDC_CLIENT_SECRET", "")
OIDC_REDIRECT_URI = os.getenv("OIDC_REDIRECT_URI", "").strip()
OIDC_SCOPES = os.getenv("OIDC_SCOPES", "openid").strip()
OIDC_ALLOWED_USERS = frozenset(
    name.strip()
    for name in os.getenv("OIDC_ALLOWED_USERS", "").split(",")
    if name.strip()
)
AUTH_SESSION_SECONDS = 43200
AUTH_SESSION_COOKIE_NAME = "home_gallery_session"
OIDC_STATE_COOKIE_NAME = "home_gallery_oidc_state"
_auth_lock = threading.RLock()
_auth_sessions = {}
_pending_oidc_logins = {}
_oidc_metadata = None
_oidc_metadata_at = 0
_oidc_metadata_lock = threading.RLock()
_oidc_jwks_clients = {}


def env_int(name, default, minimum=1, maximum=86400):
    try:
        return max(minimum, min(maximum, int(os.getenv(name, str(default)))))
    except ValueError:
        return default


def https_url(value):
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        return False


def normalized_origin(value):
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return None
        if parsed.username is not None or parsed.password is not None:
            return None
        port = parsed.port
        if port is None:
            port = 443 if parsed.scheme == "https" else 80
        return parsed.scheme.lower(), parsed.hostname.lower(), port
    except ValueError:
        return None


def validate_package_launch_url(value):
    value = str(value or "").strip()
    if not PACKAGE_URL_PATTERN.fullmatch(value):
        raise ValueError(
            "Home Gallery URL must be an HTTPS hostname with an explicit port, "
            "for example https://nas.example.net:7443"
        )
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Home Gallery URL has an invalid port") from exc
    if not parsed.hostname or port is None or not 1 <= port <= 65535:
        raise ValueError("Home Gallery URL has an invalid port")
    return value


def validate_package_port(value):
    try:
        port = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("Home Gallery port must be a number between 1024 and 65535") from exc
    if not 1024 <= port <= 65535:
        raise ValueError("Home Gallery port must be between 1024 and 65535")
    return port


def package_port_available(port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError:
        return False
    finally:
        sock.close()
    return True


def package_dsm_url(launch_url, current_url):
    launch_parts = urlsplit(launch_url)
    try:
        current_port = urlsplit(current_url).port
    except ValueError:
        current_port = None
    dsm_port = current_port or 5001
    return "https://%s:%s" % (launch_parts.hostname, dsm_port)


def atomic_write_json(path, value, mode):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".%s-" % path.name,
            delete=False,
        ) as temporary:
            json.dump(value, temporary, ensure_ascii=False, indent=2)
            temporary.write("\n")
            temporary_path = Path(temporary.name)
        temporary_path.chmod(mode)
        temporary_path.replace(path)
        path.chmod(mode)
    except OSError:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise


def package_desktop_configuration(launch_url):
    admin_url = launch_url.rstrip("/") + PACKAGE_SETTINGS_PATH
    return {
        ".url": {
            "com.homegallery.native": {
                "type": "url",
                "icon": "images/homegallery-{0}.png",
                "title": "Home Gallery",
                "desc": "Open Home Gallery",
                "url": launch_url,
                "allUsers": True,
            },
            "com.homegallery.native.settings": {
                "type": "url",
                "icon": "images/homegallery-{0}.png",
                "title": "Home Gallery Package Settings",
                "desc": "Configure Home Gallery service settings",
                "url": admin_url,
                "allUsers": False,
            },
        }
    }


def validate_auth_configuration():
    global AUTH_SESSION_SECONDS
    if AUTH_MODE not in ("none", "oidc", "dsm"):
        raise RuntimeError("AUTH_MODE must be 'none', 'oidc', or 'dsm'")
    AUTH_SESSION_SECONDS = env_int("AUTH_SESSION_SECONDS", 43200, 300, 604800)
    if AUTH_MODE == "dsm":
        synology_url = os.getenv("SYNOLOGY_URL", "").strip()
        launch_url = os.getenv("HOME_GALLERY_LAUNCH_URL", "").strip()
        synology_parts = urlsplit(synology_url)
        launch_parts = urlsplit(launch_url)
        synology_origin = normalized_origin(synology_url)
        launch_origin = normalized_origin(launch_url)
        if (
            not https_url(synology_url)
            or not synology_origin
            or synology_origin[2] == 0
            or synology_parts.path not in ("", "/")
            or synology_parts.query
            or synology_parts.fragment
        ):
            raise RuntimeError("DSM-session authentication requires a valid HTTPS Synology DSM URL")
        api_url = os.getenv("SYNOLOGY_API_URL", "").strip() or synology_url
        api_parts = urlsplit(api_url)
        api_origin = normalized_origin(api_url)
        if (
            not api_origin
            or api_origin[2] == 0
            or api_parts.path not in ("", "/")
            or api_parts.query
            or api_parts.fragment
        ):
            raise RuntimeError("DSM-session authentication requires a valid Synology Photos API URL")
        if api_parts.scheme == "http" and api_parts.hostname.casefold() not in (
            "127.0.0.1", "localhost", "::1",
        ):
            raise RuntimeError("HTTP is allowed only for the local DSM Photos API endpoint")
        if api_parts.scheme not in ("http", "https"):
            raise RuntimeError("The DSM Photos API URL must use HTTP or HTTPS")
        if (
            api_parts.scheme == "https"
            and api_parts.hostname.casefold() != synology_parts.hostname.casefold()
        ):
            raise RuntimeError("The DSM Photos API URL must use the same hostname as DSM")
        if os.getenv("SYNOLOGY_VERIFY_TLS", "true").strip().lower() in ("0", "false", "no"):
            raise RuntimeError("DSM-session authentication does not allow disabling TLS verification")
        if (
            not launch_origin
            or launch_origin[2] == 0
            or launch_parts.scheme != "https"
            or launch_parts.path not in ("", "/")
            or launch_parts.query
            or launch_parts.fragment
        ):
            raise RuntimeError("DSM-session authentication requires an HTTPS Home Gallery base URL")
        if synology_parts.hostname.casefold() != launch_parts.hostname.casefold():
            raise RuntimeError(
                "DSM-session authentication requires the Home Gallery URL to use the same hostname as DSM"
            )
        if os.getenv("HOME_GALLERY_BIND_ADDRESS", "127.0.0.1") != "127.0.0.1":
            raise RuntimeError("DSM-session authentication requires Home Gallery to bind to 127.0.0.1")
        return
    if AUTH_MODE != "oidc":
        return
    if not OIDC_DISCOVERY_URL or not https_url(OIDC_DISCOVERY_URL):
        raise RuntimeError("OIDC_DISCOVERY_URL must be an HTTPS discovery URL")
    if not OIDC_CLIENT_ID or not OIDC_CLIENT_SECRET:
        raise RuntimeError("OIDC_CLIENT_ID and OIDC_CLIENT_SECRET are required when AUTH_MODE=oidc")
    if not https_url(OIDC_REDIRECT_URI):
        raise RuntimeError("OIDC_REDIRECT_URI must be an HTTPS URL")
    redirect = urlsplit(OIDC_REDIRECT_URI)
    if redirect.path != "/auth/callback" or redirect.query or redirect.fragment:
        raise RuntimeError("OIDC_REDIRECT_URI must end with /auth/callback and have no query or fragment")
    if "openid" not in OIDC_SCOPES.split():
        raise RuntimeError("OIDC_SCOPES must include openid")


def env_float(name):
    value = os.getenv(name, "").strip()
    return float(value) if value else None


def default_settings():
    return {
        "WEATHER_LATITUDE": env_float("WEATHER_LATITUDE"),
        "WEATHER_LONGITUDE": env_float("WEATHER_LONGITUDE"),
        "WEATHER_LOCATION_LABEL": os.getenv("WEATHER_LOCATION_LABEL", "Home"),
        "WEATHER_CITY": None,
        "WEATHER_TIMEZONE": os.getenv("WEATHER_TIMEZONE", "America/New_York"),
        "WEATHER_PAGE_URL": os.getenv("WEATHER_PAGE_URL", ""),
        "NEWS_PAGE_URL": os.getenv("NEWS_PAGE_URL", "https://www.reuters.com/world/"),
        "PHOTO_ROTATE_SECONDS": env_int("PHOTO_ROTATE_SECONDS", 60, 5),
        "PHOTO_SHUFFLE": True,
        "PHOTO_IDLE_SECONDS": 30,
        "WEATHER_ON_DEMAND_SECONDS": env_int("WEATHER_ON_DEMAND_SECONDS", 30, 5),
        "PHOTO_REFRESH_SECONDS": env_int("PHOTO_REFRESH_SECONDS", 900, 60),
        "WEATHER_REFRESH_SECONDS": env_int("WEATHER_REFRESH_SECONDS", 600, 60),
    }


def device_directory(device_id):
    device_id = str(device_id or "")
    if not DEVICE_ID_PATTERN.fullmatch(device_id):
        raise ValueError("Invalid device ID")
    return DEVICES_DIR / device_id


def device_file(device_id, filename):
    if filename not in ("settings.json", "album_selection.json", "photo_source.json", "location.json"):
        raise ValueError("Invalid device data file")
    return device_directory(device_id) / filename


def ensure_device_profile(device_id):
    profile = device_directory(device_id)
    with _device_data_lock:
        DEVICES_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            DEVICES_DIR.chmod(0o700)
        except OSError:
            pass
        profile.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            profile.chmod(0o700)
        except OSError:
            pass
        if DEVICE_MIGRATION_FILE.exists():
            return

        # Preserve the previous single-device setup for the first browser that
        # visits after upgrade; subsequent browser profiles start from defaults.
        for legacy_name in ("settings.json", "album_selection.json", "location.json"):
            legacy_path = DATA / legacy_name
            target_path = profile / legacy_name
            if legacy_path.exists() and not target_path.exists():
                legacy_path.replace(target_path)

        DATA.mkdir(parents=True, exist_ok=True)
        DEVICE_MIGRATION_FILE.write_text(device_id, encoding="ascii")
        DEVICE_MIGRATION_FILE.chmod(0o600)


def read_device_json(device_id, filename):
    ensure_device_profile(device_id)
    try:
        value = json.loads(device_file(device_id, filename).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_device_json(device_id, filename, value):
    ensure_device_profile(device_id)
    path = device_file(device_id, filename)
    temporary_path = path.with_name(path.name + ".tmp")
    with _device_data_lock:
        temporary_path.write_text(json.dumps(value), encoding="utf-8")
        temporary_path.chmod(0o600)
        temporary_path.replace(path)


def app_settings(device_id):
    result = default_settings()
    saved = read_device_json(device_id, "settings.json")
    result.update({key: saved[key] for key in result if key in saved})
    return result


def validate_settings(payload):
    if not isinstance(payload, dict):
        raise ValueError("Settings must be an object")
    current = default_settings()

    latitude_value = payload.get("WEATHER_LATITUDE")
    longitude_value = payload.get("WEATHER_LONGITUDE")
    latitude_text = "" if latitude_value is None else str(latitude_value).strip()
    longitude_text = "" if longitude_value is None else str(longitude_value).strip()
    if bool(latitude_text) != bool(longitude_text):
        raise ValueError("Enter both latitude and longitude, or leave both blank")
    if latitude_text:
        try:
            latitude, longitude = float(latitude_text), float(longitude_text)
        except ValueError as exc:
            raise ValueError("Latitude and longitude must be numbers") from exc
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError("Coordinates are outside the valid range")
        current["WEATHER_LATITUDE"] = latitude
        current["WEATHER_LONGITUDE"] = longitude
    else:
        current["WEATHER_LATITUDE"] = None
        current["WEATHER_LONGITUDE"] = None

    label = str(payload.get("WEATHER_LOCATION_LABEL", "Home")).strip()
    if not label or len(label) > 80:
        raise ValueError("Location label must be between 1 and 80 characters")
    current["WEATHER_LOCATION_LABEL"] = label

    selected_city = payload.get("WEATHER_CITY")
    if selected_city is not None:
        if not isinstance(selected_city, dict):
            raise ValueError("Select a city from the search results")
        name = str(selected_city.get("name", "")).strip()
        try:
            city_latitude = float(selected_city["latitude"])
            city_longitude = float(selected_city["longitude"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Selected city has invalid coordinates") from exc
        if not name or len(name) > 120 or not (-90 <= city_latitude <= 90 and -180 <= city_longitude <= 180):
            raise ValueError("Selected city is invalid")
        current["WEATHER_CITY"] = {
            "id": selected_city.get("id"),
            "name": name,
            "admin1": str(selected_city.get("admin1", ""))[:120],
            "country": str(selected_city.get("country", ""))[:120],
            "latitude": city_latitude,
            "longitude": city_longitude,
        }

    timezone = str(payload.get("WEATHER_TIMEZONE", "America/New_York")).strip()
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(timezone)
    except (ImportError, ValueError, KeyError) as exc:
        raise ValueError("Enter a valid IANA timezone, such as America/New_York") from exc
    current["WEATHER_TIMEZONE"] = timezone

    shuffle = payload.get("PHOTO_SHUFFLE", current["PHOTO_SHUFFLE"])
    if isinstance(shuffle, str):
        if shuffle.strip().lower() not in ("true", "false"):
            raise ValueError("PHOTO_SHUFFLE must be true or false")
        shuffle = shuffle.strip().lower() == "true"
    if not isinstance(shuffle, bool):
        raise ValueError("PHOTO_SHUFFLE must be true or false")
    current["PHOTO_SHUFFLE"] = shuffle

    for key, label in (
        ("WEATHER_PAGE_URL", "Weather page URL"),
        ("NEWS_PAGE_URL", "News page URL"),
    ):
        page_url = str(payload.get(key, current[key]) or "").strip()
        if len(page_url) > 2048:
            raise ValueError("%s must be 2048 characters or less" % label)
        if page_url:
            parsed = urlsplit(page_url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError("%s must be an HTTP or HTTPS URL without embedded credentials" % label)
        current[key] = page_url

    ranges = {
        "PHOTO_ROTATE_SECONDS": (5, 86400),
        "PHOTO_IDLE_SECONDS": (5, 86400),
        "WEATHER_ON_DEMAND_SECONDS": (5, 86400),
        "PHOTO_REFRESH_SECONDS": (60, 86400),
        "WEATHER_REFRESH_SECONDS": (60, 86400),
    }
    for key, (minimum, maximum) in ranges.items():
        try:
            value = int(payload.get(key, current[key]))
        except (TypeError, ValueError) as exc:
            raise ValueError("%s must be a whole number" % key) from exc
        if not minimum <= value <= maximum:
            raise ValueError("%s must be between %s and %s seconds" % (key, minimum, maximum))
        current[key] = value
    return current


def json_bytes(value):
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


def get_oidc_metadata():
    global _oidc_metadata, _oidc_metadata_at
    with _oidc_metadata_lock:
        if _oidc_metadata and time.time() - _oidc_metadata_at < 600:
            return _oidc_metadata
        response = requests.get(OIDC_DISCOVERY_URL, timeout=10)
        response.raise_for_status()
        metadata = response.json()
        if not isinstance(metadata, dict):
            raise ValueError("Invalid OIDC discovery document")
        for key in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not https_url(str(metadata.get(key, ""))):
                raise ValueError("OIDC discovery document contains an invalid endpoint")
        if "code" not in metadata.get("response_types_supported", []):
            raise ValueError("OIDC provider does not advertise the authorization-code flow")
        if "S256" not in metadata.get("code_challenge_methods_supported", []):
            raise ValueError("OIDC provider does not advertise PKCE S256 support")
        if "RS256" not in metadata.get("id_token_signing_alg_values_supported", []):
            raise ValueError("OIDC provider does not advertise RS256 ID-token signing")
        _oidc_metadata = metadata
        _oidc_metadata_at = time.time()
        return metadata


def create_oidc_authorization():
    metadata = get_oidc_metadata()
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    now = time.time()
    with _auth_lock:
        expired_states = [
            key for key, value in _pending_oidc_logins.items()
            if value["expires"] <= now
        ]
        for key in expired_states:
            _pending_oidc_logins.pop(key, None)
        while len(_pending_oidc_logins) >= 1024:
            oldest = min(_pending_oidc_logins, key=lambda key: _pending_oidc_logins[key]["expires"])
            _pending_oidc_logins.pop(oldest, None)
        _pending_oidc_logins[state] = {
            "nonce": nonce,
            "verifier": verifier,
            "expires": now + 600,
        }
    params = {
        "client_id": OIDC_CLIENT_ID,
        "redirect_uri": OIDC_REDIRECT_URI,
        "response_type": "code",
        "scope": OIDC_SCOPES,
        "prompt": "login",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    endpoint = urlsplit(metadata["authorization_endpoint"])
    query = parse_qs(endpoint.query, keep_blank_values=True)
    query.update({key: [value] for key, value in params.items()})
    authorization_url = endpoint._replace(
        query=urlencode(query, doseq=True)
    ).geturl()
    return authorization_url, state


def render_synology_logout_page(metadata):
    endpoint = urlsplit(str((metadata or {}).get("authorization_endpoint", "")))
    if not https_url(endpoint.geturl()):
        sdk_url = ""
        oauthserver_url = ""
    else:
        endpoint_directory = endpoint.path.rsplit("/", 1)[0]
        sdk_url = endpoint._replace(
            path=endpoint_directory + "/synoSSO-1.0.0.js",
            query="",
            fragment="",
        ).geturl()
        oauthserver_url = "%s://%s" % (endpoint.scheme, endpoint.netloc)

    template = (STATIC / "oidc_logout.html").read_text(encoding="utf-8")
    replacements = {
        "__SYNOSSO_SCRIPT_TAG__": (
            '<script src="%s"></script>' % html.escape(sdk_url, quote=True)
            if sdk_url else ""
        ),
        "__SYNOSSO_SERVER_URL__": html.escape(oauthserver_url, quote=True),
        "__SYNOSSO_APP_ID__": html.escape(OIDC_CLIENT_ID, quote=True),
        "__SYNOSSO_REDIRECT_URI__": html.escape(OIDC_REDIRECT_URI, quote=True),
    }
    for placeholder, value in replacements.items():
        template = template.replace(placeholder, value)
    return template.encode("utf-8")


def consume_oidc_login(state):
    now = time.time()
    with _auth_lock:
        pending = _pending_oidc_logins.pop(state, None)
    if not pending or pending["expires"] <= now:
        return None
    return pending


def exchange_oidc_code(code, pending):
    metadata = get_oidc_metadata()
    auth_methods = metadata.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": OIDC_REDIRECT_URI,
        "code_verifier": pending["verifier"],
    }
    request_options = {}
    if "client_secret_basic" in auth_methods:
        encoded_credentials = "%s:%s" % (
            quote_plus(OIDC_CLIENT_ID, safe=""),
            quote_plus(OIDC_CLIENT_SECRET, safe=""),
        )
        basic_credentials = base64.b64encode(encoded_credentials.encode("utf-8")).decode("ascii")
        request_options["headers"] = {"Authorization": "Basic " + basic_credentials}
    elif "client_secret_post" in auth_methods:
        form["client_id"] = OIDC_CLIENT_ID
        form["client_secret"] = OIDC_CLIENT_SECRET
    else:
        raise ValueError("OIDC provider has no supported client authentication method")
    response = requests.post(
        metadata["token_endpoint"],
        data=form,
        timeout=15,
        **request_options,
    )
    response.raise_for_status()
    token_response = response.json()
    id_token = token_response.get("id_token") if isinstance(token_response, dict) else None
    if not isinstance(id_token, str) or not id_token:
        raise ValueError("OIDC token response did not include an ID token")

    header = jwt.get_unverified_header(id_token)
    algorithm = header.get("alg")
    supported_algorithms = metadata.get("id_token_signing_alg_values_supported") or []
    if algorithm != "RS256" or algorithm not in supported_algorithms:
        raise ValueError("OIDC ID token uses an unsupported signing algorithm")
    jwks_uri = metadata["jwks_uri"]
    with _oidc_metadata_lock:
        jwks_client = _oidc_jwks_clients.get(jwks_uri)
        if jwks_client is None:
            jwks_client = PyJWKClient(jwks_uri, cache_jwk_set=True, lifespan=600, timeout=10)
            _oidc_jwks_clients[jwks_uri] = jwks_client
    signing_key = jwks_client.get_signing_key_from_jwt(id_token)
    claims = jwt.decode(
        id_token,
        signing_key.key,
        algorithms=["RS256"],
        audience=OIDC_CLIENT_ID,
        issuer=metadata["issuer"],
        leeway=60,
        options={"require": ["exp", "iat", "sub", "nonce"]},
    )
    if not hmac.compare_digest(str(claims.get("nonce", "")), pending["nonce"]):
        raise ValueError("OIDC nonce did not match")
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject:
        raise ValueError("OIDC ID token did not include a subject")
    audiences = claims.get("aud")
    if isinstance(audiences, list) and len(audiences) > 1 and claims.get("azp") != OIDC_CLIENT_ID:
        raise ValueError("OIDC ID token authorized party did not match")
    if claims.get("azp") and claims["azp"] != OIDC_CLIENT_ID:
        raise ValueError("OIDC ID token authorized party did not match")

    username = (
        claims.get("username")
        or claims.get("preferred_username")
        or subject
    )
    if not isinstance(username, str) or not username:
        username = subject
    if OIDC_ALLOWED_USERS:
        identities = {
            str(value)
            for value in (subject, claims.get("username"), claims.get("preferred_username"))
            if value
        }
        if not identities.intersection(OIDC_ALLOWED_USERS):
            raise PermissionError("OIDC account is not allowed")
    return {"sub": subject, "username": username[:200]}


def public_album(album):
    """Return album metadata safe to expose to the browser."""
    return {key: album.get(key) for key in ("id", "name", "scope", "item_count")}


def public_photo_source(source):
    result = {
        key: source.get(key)
        for key in ("type", "id", "name", "scope", "item_count", "include_subdirectories")
        if source.get(key) is not None
    }
    if source.get("type") == "folder" and isinstance(source.get("path"), list):
        result["path"] = [
            {"id": entry["id"], "name": entry["name"]}
            for entry in source["path"]
            if isinstance(entry, dict) and entry.get("id") is not None and entry.get("name")
        ][:64]
    elif source.get("type") == "filesystem" and isinstance(source.get("path"), str):
        result["path"] = source["path"][:4096]
    return result


def normalize_include_subdirectories(value, default=True):
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValueError("include_subdirectories must be a boolean")
    return value


def safe_dsm_auth_failure_reason(exc):
    if not isinstance(exc, RuntimeError):
        return type(exc).__name__
    message = str(exc)
    if (
        re.fullmatch(r"Synology API returned error code [0-9]{1,6}", message)
        or re.fullmatch(
            r"Synology API SYNO\.[A-Za-z0-9_.]+\.[A-Za-z0-9_]+ "
            r"returned error code [0-9]{1,6}",
            message,
        )
        or message in {
            "Synology API redirected the request",
            "DSM did not provide a session token",
            "Synology Photos did not identify the DSM session",
        }
        or re.fullmatch(
            r"Synology Photos API is unavailable: SYNO\.[A-Za-z0-9_.]+",
            message,
        )
    ):
        return message
    return type(exc).__name__


_dsm_clients = {}
_dsm_clients_lock = threading.RLock()
_dsm_client_ttl = 300
_dsm_client_limit = 256


def _drop_dsm_client(entry):
    client = entry.get("client")
    if client is None:
        return
    client.synotoken = None
    client.dsm_cookie = None
    client._current_user = None
    client.session.cookies.clear()
    client.session.close()


def _expire_dsm_clients():
    while True:
        time.sleep(60)
        now = time.monotonic()
        with _dsm_clients_lock:
            expired = [
                key for key, entry in _dsm_clients.items()
                if now - entry["at"] >= _dsm_client_ttl
            ]
            for key in expired:
                _drop_dsm_client(_dsm_clients.pop(key))


class SynologyPhotos:
    """Read-only client for the DSM 7 Synology Photos Web API."""

    def __init__(self, dsm_cookie=None, shared_items_cache=None, shared_cache_lock=None):
        self.base = (
            os.getenv("SYNOLOGY_API_URL", "").strip()
            or os.getenv("SYNOLOGY_URL", "").strip()
        ).rstrip("/")
        self.user = os.getenv("SYNOLOGY_USERNAME", "")
        self.password = os.getenv("SYNOLOGY_PASSWORD", "")
        self.auth_mode = AUTH_MODE
        self.dsm_cookie = dsm_cookie
        self.album_name = os.getenv("SYNOLOGY_ALBUM_NAME", "").strip()
        self.album_scope = os.getenv("SYNOLOGY_ALBUM_SCOPE", "shared_with_me").strip().lower()
        self.prefix = os.getenv("SYNOLOGY_API_PREFIX", "/photo/webapi").strip("/")
        self.verify_tls = os.getenv("SYNOLOGY_VERIFY_TLS", "true").lower() not in ("0", "false", "no")
        self.session = requests.Session()
        self._session_lock = threading.RLock()
        self.api_info = None
        self.sid = None
        self.synotoken = None
        self._items_cache = shared_items_cache if shared_items_cache is not None else {}
        self._cache_lock = shared_cache_lock if shared_cache_lock is not None else threading.Lock()
        self._current_user = None

        if not self.base:
            raise RuntimeError("Set SYNOLOGY_URL")
        if self.auth_mode == "dsm":
            if dsm_cookie:
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", dsm_cookie):
                    raise RuntimeError("The DSM session cookie is invalid")
                host = urlsplit(self.base).hostname
                self.session.cookies.set("id", dsm_cookie, domain=host, path="/")
        elif not self.user or not self.password:
            raise RuntimeError("Set SYNOLOGY_URL, SYNOLOGY_USERNAME, and SYNOLOGY_PASSWORD")
        if not self.verify_tls:
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    def for_dsm_session(self, dsm_cookie):
        if self.auth_mode != "dsm":
            return self
        if not isinstance(dsm_cookie, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", dsm_cookie):
            raise RuntimeError("A valid DSM session cookie is required")
        cache_key = hashlib.sha256(dsm_cookie.encode("ascii")).hexdigest()
        now = time.monotonic()
        with _dsm_clients_lock:
            expired = [
                key for key, entry in _dsm_clients.items()
                if now - entry["at"] >= _dsm_client_ttl
            ]
            for key in expired:
                _drop_dsm_client(_dsm_clients.pop(key))
            entry = _dsm_clients.get(cache_key)
            if entry is None:
                client = SynologyPhotos(
                    dsm_cookie=dsm_cookie,
                    shared_items_cache=self._items_cache,
                )
                entry = {"client": client, "at": now}
                _dsm_clients[cache_key] = entry
            else:
                entry["at"] = now
            if len(_dsm_clients) > _dsm_client_limit:
                oldest = sorted(_dsm_clients, key=lambda key: _dsm_clients[key]["at"])
                for key in oldest[:len(_dsm_clients) - _dsm_client_limit]:
                    _drop_dsm_client(_dsm_clients.pop(key))
            return entry["client"]

    def _url(self, path):
        return self.base + "/" + self.prefix + "/" + path.lstrip("/")

    def _request_json(self, url, params=None, data=None, api_context=None):
        request = self.session.get if data is None else self.session.post
        with self._session_lock:
            response = request(
                url,
                params=params,
                data=data,
                headers={"Referer": self.base + "/"},
                timeout=20,
                verify=self.verify_tls,
                allow_redirects=False,
            )
            if 300 <= response.status_code < 400:
                raise RuntimeError("Synology API redirected the request")
            response.raise_for_status()
            result = response.json()
        if not result.get("success"):
            error = result.get("error", {})
            context = ""
            if (
                isinstance(api_context, tuple)
                and len(api_context) == 2
                and all(
                    isinstance(part, str)
                    and re.fullmatch(r"[A-Za-z0-9_.]+", part)
                    for part in api_context
                )
            ):
                context = " %s.%s" % api_context
            raise RuntimeError(
                "Synology API%s returned error code %s"
                % (context, error.get("code", "unknown"))
            )
        return result.get("data", {})

    def _refresh_dsm_token(self):
        if not self.dsm_cookie:
            raise RuntimeError("A DSM session is required")
        result = self._request_json(
            self._url("entry.cgi"),
            params={
                "api": "SYNO.API.Auth",
                "version": 6,
                "method": "token",
            },
            api_context=("SYNO.API.Auth", "token"),
        )
        token = result.get("synotoken") or result.get("SynoToken") or result.get("syno_token")
        if not isinstance(token, str) or not token or len(token) > 4096:
            raise RuntimeError("DSM did not provide a session token")
        self.synotoken = token

    def current_user(self):
        if self.auth_mode != "dsm" or not self.dsm_cookie:
            raise RuntimeError("A DSM session is required")
        if self._current_user is not None:
            return self._current_user
        data = self._api("SYNO.Foto.UserInfo", "me")
        profile = data.get("profile") or {}
        username = data.get("user_name") or data.get("name") or profile.get("user_name")
        uid = data.get("uid") or profile.get("uid") or data.get("id")
        if not isinstance(username, str) or not username or uid is None:
            raise RuntimeError("Synology Photos did not identify the DSM session")
        self._current_user = {"username": username[:200], "uid": str(uid)[:128]}
        return self._current_user

    def current_user_is_admin(self):
        if self.auth_mode != "dsm" or not self.dsm_cookie:
            raise RuntimeError("A DSM session is required")
        user = self.current_user()
        for user_type in ("local", "all"):
            try:
                data = self._api(
                    "SYNO.Core.User",
                    "list",
                    {
                        "type": user_type,
                        "offset": 0,
                        "limit": 5000,
                        "sort_by": "name",
                        "sort_direction": "ASC",
                        "additional": json.dumps(["groups", "is_admin"]),
                    },
                )
            except RuntimeError as exc:
                LOG.warning("DSM administrator lookup type=%s failed: %s", user_type, exc)
                continue
            users = data.get("users", []) if isinstance(data, dict) else []
            if isinstance(users, dict):
                users = list(users.values())
            if not isinstance(users, list):
                LOG.warning("DSM administrator lookup type=%s returned a non-list user collection", user_type)
                continue
            entry = next(
                (
                    candidate
                    for candidate in users
                    if isinstance(candidate, dict)
                    and (
                        any(
                            isinstance(candidate.get(key), str)
                            and candidate[key].casefold() == user["username"].casefold()
                            for key in ("name", "user_name", "username", "account")
                        )
                        or any(
                            candidate.get(key) is not None
                            and str(candidate[key]) == user["uid"]
                            for key in ("uid", "user_id", "id")
                        )
                    )
                ),
                None,
            )
            if not isinstance(entry, dict):
                LOG.warning("DSM administrator lookup type=%s found no matching account among %d users", user_type, len(users))
                continue
            is_admin = entry.get("is_admin")
            if isinstance(is_admin, str):
                is_admin = is_admin.casefold() in ("1", "true", "yes")
            elif isinstance(is_admin, (int, bool)):
                is_admin = bool(is_admin)
            else:
                is_admin = False
            if is_admin:
                return True
            groups = entry.get("groups", entry.get("group", []))
            LOG.warning(
                "DSM administrator lookup matched account but admin flag was false; entry_keys=%s is_admin_type=%s groups_type=%s group_count=%s group_item_types=%s group_item_keys=%s",
                sorted(str(key) for key in entry.keys()),
                type(entry.get("is_admin")).__name__,
                type(groups).__name__,
                len(groups) if isinstance(groups, list) else "unknown",
                sorted({type(group).__name__ for group in groups}) if isinstance(groups, list) else "unknown",
                sorted({
                    str(key)
                    for group in groups
                    if isinstance(group, dict)
                    for key in group.keys()
                }) if isinstance(groups, list) else "unknown",
            )
            if isinstance(groups, (str, dict)):
                groups = [groups]
            for group in groups:
                if isinstance(group, dict):
                    group = group.get("name") or group.get("group_name") or group.get("group")
                if isinstance(group, str) and group.casefold() == "administrators":
                    return True
        try:
            group_data = self._api(
                "SYNO.Core.Group.Member",
                "list",
                {"group": "administrators", "ingroup": True},
            )
        except RuntimeError as exc:
            LOG.warning("DSM administrators group lookup failed: %s", exc)
            return False
        members = group_data.get("users", []) if isinstance(group_data, dict) else []
        if isinstance(members, dict):
            members = list(members.values())
        LOG.warning(
            "DSM administrators group lookup result_keys=%s members_type=%s member_count=%s member_item_keys=%s",
            sorted(str(key) for key in group_data.keys()) if isinstance(group_data, dict) else [],
            type(members).__name__,
            len(members) if isinstance(members, list) else "unknown",
            sorted({
                str(key)
                for member in members
                if isinstance(member, dict)
                for key in member.keys()
            }) if isinstance(members, list) else "unknown",
        )
        for member in members if isinstance(members, list) else []:
            if not isinstance(member, dict):
                continue
            if any(
                isinstance(member.get(key), str)
                and member[key].casefold() == user["username"].casefold()
                for key in ("name", "user_name", "username", "account")
            ) or any(
                member.get(key) is not None and str(member[key]) == user["uid"]
                for key in ("uid", "user_id", "id")
            ):
                return True
        return False

    def logout_dsm_session(self):
        """Invalidate the browser's DSM web session and release local state."""
        if self.auth_mode != "dsm" or not self.dsm_cookie:
            return
        try:
            self._request_json(
                self._url("auth.cgi"),
                data={
                    "api": "SYNO.API.Auth",
                    "version": 3,
                    "method": "logout",
                    "session": "webui",
                },
                api_context=("SYNO.API.Auth", "logout"),
            )
        finally:
            self.synotoken = None
            self.dsm_cookie = None
            self._current_user = None
            self.session.cookies.clear()

    def _login(self):
        response = self._request_json(self._url("auth.cgi"), data={
            "api": "SYNO.API.Auth", "version": 3, "method": "login",
            "account": self.user, "passwd": self.password,
            "session": "webui", "format": "sid",
        }, api_context=("SYNO.API.Auth", "login"))
        self.sid = response.get("sid")
        self.synotoken = response.get(" SynoToken") or response.get("synotoken") or response.get("SynoToken")
        if not self.sid:
            raise RuntimeError("Synology login succeeded without a session ID")

    def _ensure_api_info(self):
        if self.api_info is not None:
            return
        result = self._request_json(self._url("query.cgi"), params={
            "api": "SYNO.API.Info", "version": 1, "method": "query",
            "query": (
                "SYNO.Foto.Browse.Album,SYNO.Foto.Browse.Item,"
                "SYNO.Foto.Browse.Folder,SYNO.Foto.Sharing.Misc,"
                "SYNO.Foto.Thumbnail,SYNO.Foto.UserInfo,"
                "SYNO.FileStation.List,SYNO.FileStation.Download,"
                "SYNO.Core.User,SYNO.Core.Group.Member"
            ),
        }, api_context=("SYNO.API.Info", "query"))
        self.api_info = result

    def _api(self, name, method, fields=None, retry=True):
        with self._session_lock:
            return self._api_locked(name, method, fields, retry)

    def _api_locked(self, name, method, fields=None, retry=True):
        if self.auth_mode == "dsm":
            if not self.dsm_cookie:
                raise RuntimeError("A DSM session is required")
            if not self.synotoken:
                self._refresh_dsm_token()
        elif not self.sid:
            self._login()
        self._ensure_api_info()
        info = self.api_info.get(name)
        if not info:
            raise RuntimeError("DSM API is unavailable: " + name)
        params = dict(fields or {})
        params.update({"api": name, "version": info.get("maxVersion", 1), "method": method})
        if self.sid:
            params["_sid"] = self.sid
        if self.synotoken:
            params["SynoToken"] = self.synotoken
        try:
            return self._request_json(
                self._url(info.get("path", "entry.cgi")),
                params=params,
                api_context=(name, method),
            )
        except RuntimeError as exc:
            # Expired or invalid DSM sessions can be renewed once.
            if retry and "error code 119" in str(exc):
                self.api_info = None
                if self.auth_mode == "dsm":
                    self._current_user = None
                    self.synotoken = None
                    self._refresh_dsm_token()
                else:
                    self.sid = None
                    self.synotoken = None
                    self._login()
                    self._ensure_api_info()
                return self._api(name, method, fields, retry=False)
            raise

    def album_items(self, device_id):
        with self._cache_lock:
            now = time.time()
            ttl = app_settings(device_id)["PHOTO_REFRESH_SECONDS"]
            cached = self._items_cache.get(device_id)
            if cached and now - cached["at"] < ttl:
                if cached["items"]:
                    return cached["items"]
                raise RuntimeError(cached.get(
                    "error",
                    "The selected source has no photos with ready thumbnails",
                ))

            selected = self.selected_source(device_id)
            if selected["type"] == "filesystem":
                photos, diagnostics = self.file_station_photo_items(
                    selected["path"], selected.get("include_subdirectories", True),
                )
                error = ""
                if not photos and diagnostics["item_limit_reached"]:
                    error = "The selected directory is too large to scan; choose a smaller directory"
                elif not photos:
                    error = "No browser-supported images were found in the selected directory"
                self._items_cache[device_id] = {
                    "items": photos,
                    "diagnostics": diagnostics,
                    "error": error,
                    "at": now,
                }
                if not photos:
                    raise RuntimeError(error)
                return photos

            all_items = []
            offset = 0
            page_size = 1000
            fields = {"additional": json.dumps(["thumbnail"])}
            if selected["type"] == "folder":
                fields["folder_id"] = selected["id"]
                fields["recursive"] = True
            else:
                if selected.get("passphrase"):
                    fields["passphrase"] = selected["passphrase"]
                else:
                    fields["album_id"] = selected["id"]
            item_limit_reached = False
            while offset < 20000:
                page_fields = dict(fields, offset=offset, limit=page_size)
                try:
                    data = self._api("SYNO.Foto.Browse.Item", "list", page_fields)
                except RuntimeError as exc:
                    if re.search(
                        r"SYNO\.Foto\.Browse\.Item\.list returned error code (602|642)",
                        str(exc),
                    ):
                        raise RuntimeError(
                            "No album or directory selected. Go to Settings to choose one."
                        ) from exc
                    raise
                page = data.get("list", [])
                all_items.extend(page)
                if len(page) < page_size:
                    break
                offset += len(page)
                if offset >= 20000:
                    item_limit_reached = True

            photos = []
            photo_item_count = 0
            live_photo_item_count = 0
            missing_thumbnail_metadata_count = 0
            xl_thumbnail_not_ready_count = 0
            for item in all_items:
                item_type = item.get("type")
                # Synology returns Live Photos with type="live" rather than
                # type="photo". They still have a displayable image thumbnail.
                if item_type not in ("photo", "live") or item.get("id") is None:
                    continue
                photo_item_count += 1
                if item_type == "live":
                    live_photo_item_count += 1
                thumb = (item.get("additional") or {}).get("thumbnail") or {}
                unit_id = thumb.get("unit_id") or item.get("id")
                cache_key = thumb.get("cache_key")
                if not unit_id or not cache_key:
                    missing_thumbnail_metadata_count += 1
                    continue
                if thumb.get("xl") != "ready":
                    xl_thumbnail_not_ready_count += 1
                    continue
                photos.append({
                    "id": str(unit_id),
                    "item_id": str(item.get("id", "")),
                    "cache_key": str(cache_key),
                    "filename": item.get("filename", ""),
                })
            diagnostics = {
                "photo_item_count": photo_item_count,
                "live_photo_item_count": live_photo_item_count,
                "displayable_photo_count": len(photos),
                "missing_thumbnail_metadata_count": missing_thumbnail_metadata_count,
                "xl_thumbnail_not_ready_count": xl_thumbnail_not_ready_count,
                "item_limit_reached": item_limit_reached,
            }
            if not photos:
                self._items_cache[device_id] = {
                    "items": [],
                    "diagnostics": diagnostics,
                    "at": now,
                }
                raise RuntimeError("The selected source has no photos with ready thumbnails")
            self._items_cache[device_id] = {
                "items": photos,
                "diagnostics": diagnostics,
                "at": now,
            }
            return photos

    def file_station_photo_items(self, root_path, include_subdirectories=True):
        """Collect browser-native images below one File Station shared folder."""
        root_path = self.validate_file_station_path(root_path)
        include_subdirectories = normalize_include_subdirectories(include_subdirectories)
        pending = [(root_path, 0)]
        visited = set()
        photos = []
        scanned_entries = 0
        truncated = False
        while (pending and scanned_entries < MAX_FILE_STATION_ITEMS
               and len(visited) < MAX_FILE_STATION_DIRECTORIES):
            current_path, depth = pending.pop()
            if current_path in visited:
                continue
            visited.add(current_path)
            entries = self.list_file_station(current_path)
            for entry in entries:
                if scanned_entries >= MAX_FILE_STATION_ITEMS:
                    truncated = True
                    break
                scanned_entries += 1
                if entry["is_dir"]:
                    if not include_subdirectories:
                        continue
                    if depth >= 64:
                        truncated = True
                    else:
                        pending.append((entry["path"], depth + 1))
                    continue
                token = hashlib.sha256(entry["path"].encode("utf-8")).hexdigest()
                photos.append({
                    "id": "fs_" + token,
                    "cache_key": "file",
                    "item_id": "",
                    "filename": entry["name"],
                    "file_path": entry["path"],
                })
        if pending:
            truncated = True
        return photos, {
            "source_type": "filesystem",
            "image_count": len(photos),
            "directory_count": len(visited),
            "scanned_entry_count": scanned_entries,
            "item_limit_reached": truncated,
            "include_subdirectories": include_subdirectories,
        }

    def album_items_diagnostics(self, device_id):
        with self._cache_lock:
            cached = self._items_cache.get(device_id) or {}
            return dict(cached.get("diagnostics") or {})

    def photo_info(self, item_id, device_id):
        item_id = str(item_id)
        if not any(photo.get("item_id") == item_id for photo in self.album_items(device_id)):
            raise FileNotFoundError("Photo is not in the selected source")
        try:
            numeric_id = int(item_id)
        except ValueError as exc:
            raise ValueError("Invalid photo ID") from exc

        fields = {
            "id": json.dumps([numeric_id]),
            "additional": json.dumps([
                "resolution", "orientation", "exif", "gps", "address", "description",
            ]),
        }
        selected = self.selected_source(device_id)
        if selected["type"] == "album" and selected.get("passphrase"):
            fields["passphrase"] = selected["passphrase"]
        data = self._api("SYNO.Foto.Browse.Item", "get", fields)
        items = data.get("list") or []
        if not items:
            raise FileNotFoundError("Photo metadata is unavailable")

        item = items[0]
        additional = item.get("additional") or {}
        address = additional.get("address") or {}
        exif = additional.get("exif") or {}
        gps = additional.get("gps") or {}
        resolution = additional.get("resolution") or {}
        address_fields = ("landmark", "route", "district", "city", "town", "village",
                          "county", "state", "country")
        exif_fields = ("camera", "lens", "focal_length", "aperture", "exposure_time", "iso")
        return {
            "filename": str(item.get("filename") or ""),
            "filesize": item.get("filesize"),
            "time": item.get("time"),
            "type": item.get("type"),
            "description": str(additional.get("description") or item.get("description") or "")[:2000],
            "resolution": {key: resolution.get(key) for key in ("width", "height") if resolution.get(key) is not None},
            "orientation": additional.get("orientation"),
            "gps": {key: gps.get(key) for key in ("latitude", "longitude") if gps.get(key) is not None},
            "address": {key: str(address[key])[:200] for key in address_fields if address.get(key)},
            "exif": {key: str(exif[key])[:200] for key in exif_fields if exif.get(key)},
        }

    def list_albums(self):
        result = []
        for scope, api_name, method in (
            ("personal", "SYNO.Foto.Browse.Album", "list"),
            ("shared_with_me", "SYNO.Foto.Sharing.Misc", "list_shared_with_me_album"),
        ):
            fields = {"offset": 0, "limit": 1000}
            if scope == "shared_with_me":
                # Shared albums are exposed by the sharing API and their items
                # can only be listed with the album passphrase, not its ID.
                fields["additional"] = json.dumps(["sharing_info"])
            data = self._api(api_name, method, fields)
            for album in data.get("list", []):
                album_id = album.get("id")
                name = album.get("name") or album.get("album_name") or ""
                if album_id is None or not name:
                    continue
                sharing_info = album.get("sharing_info")
                passphrase = album.get("passphrase")
                if not isinstance(passphrase, str) or not passphrase:
                    passphrase = (
                        sharing_info.get("passphrase")
                        if isinstance(sharing_info, dict)
                        else None
                    )
                if scope == "shared_with_me" and (
                    not isinstance(passphrase, str) or not passphrase
                ):
                    continue
                result.append({"id": str(album_id), "name": str(name), "scope": scope,
                               "item_count": album.get("item_count", album.get("count")),
                               "passphrase": passphrase})
        return sorted(result, key=lambda item: (item["name"].casefold(), item["scope"]))

    def list_folders(self, parent_id="0"):
        if self.auth_mode != "dsm":
            raise ValueError("Directory browsing is available in the native DSM package")
        parent_id = str(parent_id)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", parent_id):
            raise ValueError("Invalid directory ID")
        result = []
        offset = 0
        page_size = 1000
        while offset < 20000:
            data = self._api("SYNO.Foto.Browse.Folder", "list", {
                "id": parent_id,
                "offset": offset,
                "limit": page_size,
                "sort_by": json.dumps("filename"),
                "sort_direction": json.dumps("asc"),
            })
            page = data.get("list", [])
            for folder in page:
                folder_id = folder.get("id", folder.get("folder_id"))
                name = folder.get("name") or folder.get("folder_name") or ""
                if folder_id is None or not name:
                    continue
                folder_id = str(folder_id)
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", folder_id):
                    continue
                result.append({
                    "id": folder_id,
                    "name": str(name)[:300],
                    "parent_id": parent_id,
                    "item_count": folder.get("item_count", folder.get("count")),
                })
            if len(page) < page_size:
                break
            offset += len(page)
        return sorted(result, key=lambda item: item["name"].casefold())

    @staticmethod
    def validate_file_station_path(path):
        if (not isinstance(path, str) or not path.startswith("/")
                or path.startswith("//") or len(path) > 4096
                or "\\" in path or any(ord(char) < 32 for char in path)):
            raise ValueError("Invalid shared-folder path")
        components = path[1:].split("/")
        if not components or any(
                not component or component in (".", "..")
                for component in components):
            raise ValueError("Invalid shared-folder path")
        return path

    def list_file_station(self, path=None):
        """List DSM-accessible shares, directories, and browser-renderable images."""
        if self.auth_mode != "dsm":
            raise ValueError("File browsing is available in the native DSM package")
        if path in (None, ""):
            entries = []
            offset = 0
            page_size = 1000
            while offset < MAX_FILE_STATION_ITEMS:
                data = self._api("SYNO.FileStation.List", "list_share", {
                    "offset": offset,
                    "limit": page_size,
                    "sort_by": json.dumps("name"),
                    "sort_direction": json.dumps("asc"),
                })
                page = data.get("shares", [])
                for share in page:
                    share_path = share.get("path")
                    name = share.get("name")
                    if not isinstance(name, str) or not name or share.get("isdir") is not True:
                        continue
                    try:
                        share_path = self.validate_file_station_path(share_path)
                    except ValueError:
                        continue
                    if posixpath.dirname(share_path) != "/":
                        continue
                    entries.append({
                        "name": name[:300],
                        "path": share_path,
                        "is_dir": True,
                    })
                if len(page) < page_size:
                    break
                offset += len(page)
            return sorted(entries, key=lambda entry: entry["name"].casefold())

        path = self.validate_file_station_path(path)
        entries = []
        offset = 0
        page_size = 1000
        while offset < MAX_FILE_STATION_ITEMS:
            data = self._api("SYNO.FileStation.List", "list", {
                "folder_path": json.dumps(path),
                "offset": offset,
                "limit": page_size,
                "sort_by": json.dumps("name"),
                "sort_direction": json.dumps("asc"),
                "filetype": json.dumps("all"),
            })
            page = data.get("files", [])
            for item in page:
                name = item.get("name")
                item_path = item.get("path")
                is_dir = item.get("isdir") is True
                if not isinstance(name, str) or not name or not isinstance(item_path, str):
                    continue
                try:
                    item_path = self.validate_file_station_path(item_path)
                except ValueError:
                    continue
                if posixpath.dirname(item_path) != path:
                    continue
                if is_dir:
                    entries.append({
                        "name": name[:300],
                        "path": item_path,
                        "is_dir": True,
                    })
                elif Path(name).suffix.lower() in SUPPORTED_BROWSER_IMAGE_TYPES:
                    entries.append({
                        "name": name[:300],
                        "path": item_path,
                        "is_dir": False,
                        "size": (item.get("additional") or {}).get("size"),
                    })
            if len(page) < page_size:
                break
            offset += len(page)
        return sorted(
            entries,
            key=lambda entry: (
                not entry["is_dir"],
                entry["name"].casefold(),
            ),
        )

    def save_file_station_folder(self, path, device_id, include_subdirectories=None):
        if self.auth_mode != "dsm":
            raise ValueError("File browsing is available in the native DSM package")
        path = self.validate_file_station_path(path)
        previous = read_device_json(device_id, "photo_source.json")
        if (include_subdirectories is None
                and previous.get("type") == "filesystem"
                and previous.get("path") == path):
            include_subdirectories = previous.get("include_subdirectories")
        include_subdirectories = normalize_include_subdirectories(include_subdirectories)
        parent_path = posixpath.dirname(path)
        entries = self.list_file_station(None if parent_path == "/" else parent_path)
        match = next(
            (entry for entry in entries
             if entry["is_dir"] and entry["path"] == path),
            None,
        )
        if not match:
            raise ValueError("Directory is not available to this DSM user")
        # Verify that the user can also enumerate the selected folder itself;
        # a visible folder name alone is not enough to read its contents.
        self.list_file_station(path)
        selected = {
            "type": "filesystem",
            "path": match["path"],
            "name": match["name"],
            "include_subdirectories": include_subdirectories,
        }
        write_device_json(device_id, "photo_source.json", selected)
        with self._cache_lock:
            self._items_cache.pop(device_id, None)
        return selected

    def selected_album(self, device_id):
        selected = read_device_json(device_id, "album_selection.json")
        if selected.get("id") and selected.get("scope") in ("personal", "shared_with_me"):
            return selected
        if not self.album_name:
            if self.auth_mode == "dsm":
                raise RuntimeError("No album or directory selected")
            raise RuntimeError("Choose an album in Home Gallery settings")
        albums = self.list_albums()
        matches = [a for a in albums if a["scope"] == self.album_scope and
                   a["name"].casefold() == self.album_name.casefold()]
        if len(matches) != 1:
            available = ", ".join(a["name"] for a in albums) or "none visible"
            raise RuntimeError("Configured album not found or ambiguous. Albums visible: " + available)
        return matches[0]

    def _refresh_shared_album_selection(self, device_id, selected):
        passphrase = selected.get("passphrase")
        if selected.get("scope") != "shared_with_me" or (
            isinstance(passphrase, str) and passphrase
        ):
            return selected
        try:
            refreshed = next(
                (
                    album for album in self.list_albums()
                    if album["scope"] == "shared_with_me" and album["id"] == str(selected["id"])
                ),
                None,
            )
        except Exception:
            return selected
        if not refreshed:
            return selected
        write_device_json(device_id, "album_selection.json", refreshed)
        if self.auth_mode == "dsm":
            write_device_json(device_id, "photo_source.json", {
                "type": "album",
                "id": refreshed["id"],
                "name": refreshed["name"],
                "scope": refreshed["scope"],
                "item_count": refreshed.get("item_count"),
                "passphrase": refreshed.get("passphrase"),
            })
        return refreshed

    def selected_source(self, device_id):
        if self.auth_mode == "dsm":
            selected = read_device_json(device_id, "photo_source.json")
            folder_id = str(selected.get("id", ""))
            if (selected.get("type") == "folder"
                    and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", folder_id)):
                return {
                    "type": "folder",
                    "id": folder_id,
                    "name": str(selected.get("name") or "Selected directory")[:300],
                    "parent_id": str(selected.get("parent_id") or "0"),
                    "path": selected.get("path") if isinstance(selected.get("path"), list) else [],
                }
            if selected.get("type") == "filesystem":
                try:
                    file_path = self.validate_file_station_path(selected.get("path"))
                except ValueError:
                    file_path = None
                if file_path:
                    include_subdirectories = selected.get("include_subdirectories")
                    if not isinstance(include_subdirectories, bool):
                        include_subdirectories = True
                    return {
                        "type": "filesystem",
                        "path": file_path,
                        "name": str(selected.get("name") or posixpath.basename(file_path))[:300],
                        "include_subdirectories": include_subdirectories,
                    }
            album = read_device_json(device_id, "album_selection.json")
            if album.get("id") and album.get("scope") in ("personal", "shared_with_me"):
                album = self._refresh_shared_album_selection(device_id, album)
                return {"type": "album", **album}
            if self.album_name:
                return {"type": "album", **self.selected_album(device_id)}
            return {
                "type": "folder",
                "id": "0",
                "name": "Personal Photos",
                "parent_id": "0",
                "path": [{"id": "0", "name": "Personal Photos"}],
            }
        return {"type": "album", **self.selected_album(device_id)}

    def save_album(self, album_id, scope, device_id):
        if scope not in ("personal", "shared_with_me"):
            raise ValueError("Invalid album scope")
        match = next((a for a in self.list_albums() if a["id"] == str(album_id) and a["scope"] == scope), None)
        if not match:
            raise ValueError("Album is not available to this Synology account")
        write_device_json(device_id, "album_selection.json", match)
        if self.auth_mode == "dsm":
            write_device_json(device_id, "photo_source.json", {
                "type": "album",
                "id": match["id"],
                "name": match["name"],
                "scope": match["scope"],
            })
        with self._cache_lock:
            self._items_cache.pop(device_id, None)
        return match

    def save_folder(self, folder_id, parent_id, device_id, path=None):
        if self.auth_mode != "dsm":
            raise ValueError("Directory browsing is available in the native DSM package")
        folder_id = str(folder_id)
        parent_id = str(parent_id)
        if folder_id == "0" and parent_id == "0":
            match = {"id": "0", "name": "Personal Photos", "parent_id": "0"}
        else:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", folder_id):
                raise ValueError("Invalid directory ID")
            match = next(
                (folder for folder in self.list_folders(parent_id)
                 if folder["id"] == folder_id),
                None,
            )
            if not match:
                raise ValueError("Directory is not available to this DSM user")
        safe_path = [{"id": "0", "name": "Personal Photos"}]
        if folder_id != "0" or parent_id != "0":
            if not isinstance(path, list) or not 1 < len(path) <= 64:
                raise ValueError("Directory path is required")
            candidate_path = []
            for entry in path:
                if not isinstance(entry, dict):
                    raise ValueError("Invalid directory path")
                entry_id = str(entry.get("id", ""))
                entry_name = str(entry.get("name", ""))
                if (not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", entry_id)
                        or not entry_name or len(entry_name) > 300):
                    raise ValueError("Invalid directory path")
                candidate_path.append({"id": entry_id, "name": entry_name})
            if (candidate_path[0]["id"] != "0"
                    or candidate_path[-1]["id"] != folder_id
                    or candidate_path[-2]["id"] != match["parent_id"]):
                raise ValueError("Directory path does not match the selected directory")
            safe_path = candidate_path
        selected = {
            "type": "folder",
            "id": match["id"],
            "name": match["name"],
            "parent_id": match["parent_id"],
            "path": safe_path,
        }
        write_device_json(device_id, "photo_source.json", selected)
        with self._cache_lock:
            self._items_cache.pop(device_id, None)
        return selected

    def thumbnail(self, unit_id, cache_key, device_id):
        photos = self.album_items(device_id)
        photo = next(
            (p for p in photos
             if p["id"] == unit_id and p["cache_key"] == cache_key),
            None,
        )
        if not photo:
            raise FileNotFoundError("Photo is not in the selected source")
        selected = self.selected_source(device_id)
        if selected["type"] == "filesystem":
            return self.file_station_image(photo["file_path"])
        info = self.api_info.get("SYNO.Foto.Thumbnail") if self.api_info else None
        if not info:
            self._ensure_api_info()
            info = self.api_info.get("SYNO.Foto.Thumbnail")
        params = {"api": "SYNO.Foto.Thumbnail", "method": "get",
                  "version": info.get("maxVersion", 1), "id": unit_id,
                  "cache_key": cache_key, "type": "unit", "size": "xl"}
        if self.sid:
            params["_sid"] = self.sid
        if selected["type"] == "album" and selected.get("passphrase"):
            params["passphrase"] = selected["passphrase"]
        if self.synotoken:
            params["SynoToken"] = self.synotoken
        with self._session_lock:
            response = self.session.get(
                self._url(info.get("path", "entry.cgi")),
                params=params,
                timeout=30,
                verify=self.verify_tls,
                allow_redirects=False,
            )
            if 300 <= response.status_code < 400:
                raise RuntimeError("Synology API redirected the thumbnail request")
            response.raise_for_status()
        return response.content, response.headers.get("Content-Type", "image/jpeg")

    def file_station_image(self, file_path):
        file_path = self.validate_file_station_path(file_path)
        mime = SUPPORTED_BROWSER_IMAGE_TYPES.get(Path(file_path).suffix.lower())
        if not mime:
            raise FileNotFoundError("File format is not supported by the browser")
        info = self.api_info.get("SYNO.FileStation.Download") if self.api_info else None
        if not info:
            self._ensure_api_info()
            info = self.api_info.get("SYNO.FileStation.Download")
        if not info:
            raise RuntimeError("Synology File Station download API is unavailable")
        params = {
            "api": "SYNO.FileStation.Download",
            "version": info.get("maxVersion", 2),
            "method": "download",
            "path": json.dumps([file_path]),
            "mode": json.dumps("open"),
        }
        if self.synotoken:
            params["SynoToken"] = self.synotoken
        for attempt in range(2):
            refresh_token = False
            request_params = dict(params)
            if self.synotoken:
                request_params["SynoToken"] = self.synotoken
            else:
                request_params.pop("SynoToken", None)
            with self._session_lock:
                response = self.session.get(
                    self._url(info.get("path", "entry.cgi")),
                    params=request_params,
                    headers={"Referer": self.base + "/"},
                    timeout=60,
                    verify=self.verify_tls,
                    allow_redirects=False,
                )
                try:
                    if 300 <= response.status_code < 400:
                        raise RuntimeError("Synology File Station redirected the image request")
                    response.raise_for_status()
                    content_type = response.headers.get("Content-Type", "").lower()
                    if "json" in content_type:
                        try:
                            result = response.json()
                        except ValueError:
                            result = {}
                        if isinstance(result, dict) and result.get("success") is False:
                            code = str((result.get("error") or {}).get("code", "unknown"))
                            if code == "119" and attempt == 0 and self.auth_mode == "dsm":
                                refresh_token = True
                            else:
                                raise RuntimeError(
                                    "Synology API SYNO.FileStation.Download.download "
                                    "returned error code %s" % code
                                )
                        else:
                            raise RuntimeError("Synology File Station did not return an image")
                    else:
                        content_length = response.headers.get("Content-Length")
                        if (content_length and content_length.isdigit()
                                and int(content_length) > MAX_BROWSER_IMAGE_BYTES):
                            raise RuntimeError("Image exceeds the Home Gallery size limit")
                        body = response.content
                        if len(body) > MAX_BROWSER_IMAGE_BYTES:
                            raise RuntimeError("Image exceeds the Home Gallery size limit")
                        return body, mime
                finally:
                    response.close()
            if refresh_token:
                self.synotoken = None
                self._refresh_dsm_token()
                continue
            break
        raise RuntimeError("Could not refresh the DSM session for the File Station image request")


photos = SynologyPhotos()
if AUTH_MODE == "dsm":
    threading.Thread(target=_expire_dsm_clients, name="dsm-session-cleanup", daemon=True).start()


def current_location(device_id):
    settings = app_settings(device_id)
    latitude = settings["WEATHER_LATITUDE"]
    longitude = settings["WEATHER_LONGITUDE"]
    if latitude is not None and longitude is not None:
        location = {"latitude": latitude, "longitude": longitude,
                    "label": settings["WEATHER_LOCATION_LABEL"]}
        location["city"] = cached_city(location)
        location["city_source"] = "openstreetmap"
        queue_city_lookup(location, device_id)
        return location
    selected_city = settings.get("WEATHER_CITY")
    if selected_city:
        label = settings["WEATHER_LOCATION_LABEL"]
        if label.strip().casefold() == "home":
            label = selected_city["name"]
        return {
            "latitude": selected_city["latitude"],
            "longitude": selected_city["longitude"],
            "label": label,
            "city": selected_city["name"],
            "city_source": "selected",
        }
    location = read_device_json(device_id, "location.json")
    if location:
        location["label"] = settings["WEATHER_LOCATION_LABEL"]
        location["city"] = cached_city(location)
        location["city_source"] = "openstreetmap"
        queue_city_lookup(location, device_id)
        return location
    return None


WEATHER_CODES = {
    0: "Clear sky", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Freezing fog", 51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    56: "Freezing drizzle", 57: "Heavy freezing drizzle", 61: "Light rain", 63: "Rain", 65: "Heavy rain",
    66: "Freezing rain", 67: "Heavy freezing rain", 71: "Light snow", 73: "Snow", 75: "Heavy snow",
    77: "Snow grains", 80: "Rain showers", 81: "Showers", 82: "Heavy showers", 85: "Snow showers",
    86: "Heavy snow showers", 95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Heavy thunderstorm with hail",
}
_weather_cache = {}
_weather_lock = threading.Lock()
_city_request_lock = threading.Lock()
_city_pending_lock = threading.Lock()
_city_pending = set()


def coordinate_key(location):
    return "%.2f,%.2f" % (round(float(location["latitude"]), 2), round(float(location["longitude"]), 2))


def geocoder_endpoint():
    return os.getenv("WEATHER_GEOCODER_URL", "https://nominatim.openstreetmap.org/reverse").strip()


def load_city_cache():
    try:
        value = json.loads(CITY_CACHE_FILE.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def cached_city(location):
    key = coordinate_key(location)
    cache = load_city_cache()
    if cache.get("version") != CITY_CACHE_VERSION or cache.get("provider") != geocoder_endpoint():
        return None
    return (cache.get("locations") or {}).get(key)


def queue_city_lookup(location, device_id):
    if not location or location.get("city") or cached_city(location) is not None:
        return
    key = coordinate_key(location)
    with _city_pending_lock:
        if key in _city_pending:
            return
        _city_pending.add(key)
    threading.Thread(target=lookup_city, args=(dict(location), key, device_id), daemon=True).start()


def lookup_city(location, key, device_id):
    try:
        with _city_request_lock:
            cache = load_city_cache()
            endpoint = geocoder_endpoint()
            last_request = float(cache.get("last_request_at", 0) or 0)
            delay = 1.05 - (time.time() - last_request)
            if delay > 0:
                time.sleep(delay)
            cache["last_request_at"] = time.time()
            if cache.get("version") != CITY_CACHE_VERSION or cache.get("provider") != endpoint:
                cache["locations"] = {}
            cache["version"] = CITY_CACHE_VERSION
            cache["provider"] = endpoint
            DATA.mkdir(parents=True, exist_ok=True)
            CITY_CACHE_FILE.write_text(json.dumps(cache), encoding="utf-8")
            CITY_CACHE_FILE.chmod(0o600)

            response = requests.get(endpoint, params={
                "format": "jsonv2",
                "lat": round(float(location["latitude"]), 2),
                "lon": round(float(location["longitude"]), 2),
                "zoom": 14,
                "addressdetails": 1,
            }, headers={
                "User-Agent": "HomeGallery/1.0 (self-hosted photo and weather display)"
            }, timeout=12)
            response.raise_for_status()
            result = response.json()

        address = result.get("address") or {}
        place = (address.get("city") or address.get("town") or address.get("village") or
                 address.get("municipality") or address.get("hamlet") or address.get("locality") or
                 address.get("suburb") or address.get("city_district") or address.get("county"))
        region = address.get("state") or address.get("region") or address.get("state_district")
        city = place
        if place and region and place.casefold() != region.casefold():
            city = "%s, %s" % (place, region)

        cache = load_city_cache()
        locations = cache.get("locations") or {}
        locations[key] = city or ""
        cache["locations"] = dict(list(locations.items())[-32:])
        CITY_CACHE_FILE.write_text(json.dumps(cache), encoding="utf-8")
        CITY_CACHE_FILE.chmod(0o600)
        with _weather_lock:
            _weather_cache.clear()
    except Exception as exc:
        LOG.info("Could not look up weather city (%s)", type(exc).__name__)
    finally:
        with _city_pending_lock:
            _city_pending.discard(key)


def get_weather(device_id):
    location = current_location(device_id)
    if not location:
        return {"configured": False}
    with _weather_lock:
        settings = app_settings(device_id)
        cached = _weather_cache.get(device_id)
        if cached and cached["data"] and time.time() - cached["at"] < settings["WEATHER_REFRESH_SECONDS"]:
            return cached["data"]
        params = {
            "latitude": location["latitude"], "longitude": location["longitude"],
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,is_day,precipitation,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "temperature_unit": "fahrenheit", "wind_speed_unit": "mph",
            "timezone": settings["WEATHER_TIMEZONE"], "forecast_days": 7,
        }
        response = requests.get("https://api.open-meteo.com/v1/forecast", params=params, timeout=15)
        response.raise_for_status()
        payload = response.json()
        current = payload.get("current", {})
        daily = payload.get("daily", {})
        daily_times = daily.get("time", [])
        daily_codes = daily.get("weather_code", [])
        daily_highs = daily.get("temperature_2m_max", [])
        daily_lows = daily.get("temperature_2m_min", [])
        daily_rain = daily.get("precipitation_probability_max", [])
        forecast = [{
            "date": day,
            "condition": WEATHER_CODES.get(daily_codes[index], "Weather") if index < len(daily_codes) else "Weather",
            "high": daily_highs[index] if index < len(daily_highs) else None,
            "low": daily_lows[index] if index < len(daily_lows) else None,
            "rain_chance": daily_rain[index] if index < len(daily_rain) else None,
        } for index, day in enumerate(daily_times)]
        result = {
            "configured": True,
            "location": location.get("label", settings["WEATHER_LOCATION_LABEL"]),
            "city": location.get("city"),
            "city_source": location.get("city_source"),
            "latitude": location.get("latitude"),
            "longitude": location.get("longitude"),
            "temperature": current.get("temperature_2m"),
            "feels_like": current.get("apparent_temperature"),
            "humidity": current.get("relative_humidity_2m"),
            "wind_mph": current.get("wind_speed_10m"),
            "precipitation": current.get("precipitation"),
            "condition": WEATHER_CODES.get(current.get("weather_code"), "Weather"),
            "high": (daily.get("temperature_2m_max") or [None])[0],
            "low": (daily.get("temperature_2m_min") or [None])[0],
            "rain_chance": (daily.get("precipitation_probability_max") or [None])[0],
            "forecast": forecast,
        }
        _weather_cache[device_id] = {"at": time.time(), "data": result}
        return result


class Handler(BaseHTTPRequestHandler):
    server_version = "HomeGallery/1.0"

    def log_message(self, fmt, *args):
        parts = self.requestline.split(" ", 2)
        if len(parts) == 3:
            method, target, protocol = parts
            parsed_target = urlsplit(target)
            safe_target = parsed_target.path + ("?[redacted]" if parsed_target.query else "")
            LOG.info("%s - %s %s %s", self.address_string(), method, safe_target, protocol)
        else:
            LOG.info("%s - request", self.address_string())

    def _cookie_value(self, cookie_name):
        for part in self.headers.get("Cookie", "").split(";"):
            name, separator, value = part.strip().partition("=")
            if separator and name == cookie_name:
                return value.strip()
        return ""

    def _unique_cookie_value(self, cookie_name):
        values = []
        for header in self.headers.get_all("Cookie", []):
            for part in header.split(";"):
                name, separator, value = part.strip().partition("=")
                if name == cookie_name:
                    if not separator:
                        return ""
                    values.append(value.strip())
        return values[0] if len(values) == 1 else ""

    def _set_device_context(self):
        cookie_value = self._cookie_value(DEVICE_COOKIE_NAME)
        if DEVICE_ID_PATTERN.fullmatch(cookie_value):
            self.device_id = cookie_value
            self._new_device_cookie = False
        else:
            self.device_id = secrets.token_hex(16)
            self._new_device_cookie = True
        self.profile_id = self.device_id
        self.photos = photos
        if AUTH_MODE != "dsm":
            ensure_device_profile(self.profile_id)

    def _current_dsm_user(self):
        dsm_cookie = self._unique_cookie_value("id")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", dsm_cookie):
            self._dsm_auth_failure = "missing"
            return None
        try:
            self.photos = photos.for_dsm_session(dsm_cookie)
            user = self.photos.current_user()
        except requests.RequestException as exc:
            LOG.info("Could not validate DSM session (%s)", type(exc).__name__)
            self._dsm_auth_failure = "unavailable"
            return None
        except Exception as exc:
            LOG.info(
                "Could not validate DSM session (%s)",
                safe_dsm_auth_failure_reason(exc),
            )
            self._dsm_auth_failure = (
                "invalid" if "error code 119" in str(exc) else "photos"
            )
            return None
        self._dsm_auth_failure = None
        self.auth_user = user
        profile_key = "%s:%s" % (user["uid"], self.device_id)
        self.profile_id = hashlib.sha256(profile_key.encode("utf-8")).hexdigest()[:32]
        ensure_device_profile(self.profile_id)
        return user

    def _current_auth_session(self):
        if AUTH_MODE != "oidc":
            return None
        session_id = self._cookie_value(AUTH_SESSION_COOKIE_NAME)
        if not session_id or len(session_id) > 128:
            return None
        now = time.time()
        with _auth_lock:
            expired = [
                key for key, value in _auth_sessions.items()
                if value["expires"] <= now
            ]
            for key in expired:
                _auth_sessions.pop(key, None)
            session = _auth_sessions.get(session_id)
        if session:
            self.auth_user = session["user"]
        return session

    def _dsm_sign_in_page(self):
        # DSM owns the sign-in experience. The configured URL is validated at
        # startup and is the same host required for DSM cookie forwarding.
        dsm_url = os.getenv("SYNOLOGY_URL", "").strip()
        parts = urlsplit(dsm_url)
        sign_in_url = urlunsplit((
            parts.scheme,
            parts.netloc,
            parts.path or "/",
            urlencode({"launchApp": "com.homegallery.native"}),
            "",
        ))
        return self._redirect(sign_in_url)

    def _require_auth(self, path):
        if AUTH_MODE == "dsm":
            if self._current_dsm_user():
                return True
            failure = getattr(self, "_dsm_auth_failure", "missing")
            if path.startswith("/api/") or path.startswith("/image/"):
                if failure in ("missing", "invalid"):
                    self._send(401, json_bytes({"error": "Sign in to DSM to continue"}), "application/json; charset=utf-8")
                elif failure == "unavailable":
                    self._send(502, json_bytes({"error": "Could not verify the DSM session"}), "application/json; charset=utf-8")
                else:
                    self._send(403, json_bytes({"error": "Synology Photos is unavailable for this DSM user"}), "application/json; charset=utf-8")
            else:
                if failure in ("missing", "invalid"):
                    self._dsm_sign_in_page()
                elif failure == "unavailable":
                    self._send(502, b"Could not verify the DSM session", "text/plain; charset=utf-8")
                else:
                    self._send(403, b"Synology Photos is unavailable for this DSM user", "text/plain; charset=utf-8")
            return False
        if AUTH_MODE != "oidc" or self._current_auth_session():
            return True
        if path.startswith("/api/"):
            self._send(401, json_bytes({"error": "Sign in is required"}), "application/json; charset=utf-8")
        elif path.startswith("/image/"):
            self._send(401, b"Sign in is required", "text/plain; charset=utf-8")
        else:
            self._redirect("/login")
        return False

    def _require_package_admin(self, api=False):
        if AUTH_MODE != "dsm":
            if api:
                self._send(404, json_bytes({"error": "Package settings are available only in the native DSM package"}),
                           "application/json; charset=utf-8")
            else:
                self._send(404, b"Not found", "text/plain; charset=utf-8")
            return False
        try:
            self.photos.current_user()
        except Exception as exc:
            LOG.info("Could not verify DSM session for package settings (%s)", type(exc).__name__)
            if api:
                self._send(401, json_bytes({"error": "A DSM session is required"}),
                           "application/json; charset=utf-8")
            else:
                self._send(401, b"A DSM session is required", "text/plain; charset=utf-8")
            return False
        return True

    def _same_origin_post(self):
        expected_url = (
            os.getenv("HOME_GALLERY_LAUNCH_URL", "")
            if AUTH_MODE == "dsm"
            else OIDC_REDIRECT_URI
        )
        expected_origin = normalized_origin(expected_url)
        origin = self.headers.get("Origin")
        if origin and origin.strip().lower() == "null":
            # Some browsers serialize this form-navigation Origin as "null".
            # Accept only when Fetch Metadata and the configured public host
            # both confirm that the request is same-origin.
            fetch_site = self.headers.get("Sec-Fetch-Site", "").strip().lower()
            request_host = self.headers.get("Host", "")
            try:
                parsed_host = urlsplit("//" + request_host)
                host = parsed_host.hostname
                port = parsed_host.port
            except ValueError:
                return False
            if not host or parsed_host.username or parsed_host.password:
                return False
            default_port = 443 if expected_origin and expected_origin[0] == "https" else 80
            actual_host_origin = (
                expected_origin[0],
                host.lower(),
                port or default_port,
            ) if expected_origin else None
            return (
                fetch_site == "same-origin"
                and actual_host_origin == expected_origin
            )
        if origin:
            actual_origin = normalized_origin(origin)
        else:
            referer = self.headers.get("Referer", "")
            actual_origin = normalized_origin(referer)
        return bool(actual_origin and expected_origin) and actual_origin == expected_origin

    def _send(self, status, body, content_type, cache="no-store", headers=()):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if AUTH_MODE == "dsm":
            dsm_parts = urlsplit(os.getenv("SYNOLOGY_URL", ""))
            dsm_origin = "%s://%s" % (dsm_parts.scheme, dsm_parts.netloc)
            self.send_header("Content-Security-Policy", "frame-ancestors 'self' %s" % dsm_origin)
        else:
            self.send_header("X-Frame-Options", "DENY")
        if getattr(self, "_new_device_cookie", False):
            secure = "; Secure" if AUTH_MODE in ("oidc", "dsm") else ""
            self.send_header(
                "Set-Cookie",
                "%s=%s; Path=/; Max-Age=315360000; HttpOnly; SameSite=Lax%s" %
                (DEVICE_COOKIE_NAME, self.device_id, secure),
            )
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, location, status=302, headers=()):
        return self._send(status, b"", "text/plain; charset=utf-8",
                          headers=[("Location", location), *headers])

    def _clear_oidc_state_cookie(self):
        return (
            "Set-Cookie",
            "%s=; Path=/auth/callback; Max-Age=0; HttpOnly; SameSite=Lax; Secure" %
            OIDC_STATE_COOKIE_NAME,
        )

    def _oidc_login(self):
        if self._current_auth_session():
            return self._redirect("/")
        try:
            authorization_url, state = create_oidc_authorization()
        except Exception as exc:
            LOG.warning("Could not start OIDC sign-in (%s)", type(exc).__name__)
            return self._redirect("/login?error=unavailable")
        state_cookie = (
            "Set-Cookie",
            "%s=%s; Path=/auth/callback; Max-Age=600; HttpOnly; SameSite=Lax; Secure" %
            (OIDC_STATE_COOKIE_NAME, state),
        )
        return self._redirect(authorization_url, headers=[state_cookie])

    def _oidc_callback(self):
        query = parse_qs(urlsplit(self.path).query)
        state = query.get("state", [""])[0]
        state_cookie = self._cookie_value(OIDC_STATE_COOKIE_NAME)
        clear_state_cookie = self._clear_oidc_state_cookie()
        if (not state or not state_cookie or
                not hmac.compare_digest(state, state_cookie)):
            return self._redirect("/login?error=invalid_state", headers=[clear_state_cookie])
        pending = consume_oidc_login(state)
        if not pending:
            return self._redirect("/login?error=expired", headers=[clear_state_cookie])
        if query.get("error"):
            return self._redirect("/login?error=signin_failed", headers=[clear_state_cookie])
        code = query.get("code", [""])[0]
        if not code or len(code) > 4096:
            return self._redirect("/login?error=signin_failed", headers=[clear_state_cookie])
        try:
            user = exchange_oidc_code(code, pending)
        except PermissionError:
            return self._redirect("/login?error=not_allowed", headers=[clear_state_cookie])
        except (PyJWTError, requests.RequestException, ValueError, KeyError) as exc:
            LOG.warning("Could not complete OIDC sign-in (%s)", type(exc).__name__)
            return self._redirect("/login?error=signin_failed", headers=[clear_state_cookie])
        except Exception as exc:
            LOG.warning("Could not complete OIDC sign-in (%s)", type(exc).__name__)
            return self._redirect("/login?error=signin_failed", headers=[clear_state_cookie])

        now = time.time()
        session_id = secrets.token_urlsafe(32)
        with _auth_lock:
            expired = [
                key for key, value in _auth_sessions.items()
                if value["expires"] <= now
            ]
            for key in expired:
                _auth_sessions.pop(key, None)
            _auth_sessions[session_id] = {
                "user": user,
                "expires": now + AUTH_SESSION_SECONDS,
            }
        session_cookie = (
            "Set-Cookie",
            "%s=%s; Path=/; Max-Age=%s; HttpOnly; SameSite=Lax; Secure" %
            (AUTH_SESSION_COOKIE_NAME, session_id, AUTH_SESSION_SECONDS),
        )
        return self._redirect("/", headers=[clear_state_cookie, session_cookie])

    def _logout(self):
        if AUTH_MODE == "dsm":
            dsm_cookie = self._unique_cookie_value("id")
            if re.fullmatch(r"[A-Za-z0-9_-]{1,256}", dsm_cookie):
                try:
                    self.photos = photos.for_dsm_session(dsm_cookie)
                    self.photos.logout_dsm_session()
                except Exception as exc:
                    LOG.info("Could not invalidate DSM session (%s)", safe_dsm_auth_failure_reason(exc))
            expired_cookie = (
                "id=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax; Secure"
            )
            return self._redirect("/", headers=[("Set-Cookie", expired_cookie)])
        if AUTH_MODE != "oidc":
            return self._send(404, b"Not found", "text/plain; charset=utf-8")
        session_id = self._cookie_value(AUTH_SESSION_COOKIE_NAME)
        with _auth_lock:
            _auth_sessions.pop(session_id, None)
        try:
            metadata = get_oidc_metadata()
        except Exception as exc:
            LOG.warning("Could not prepare Synology SSO sign-out (%s)", type(exc).__name__)
            metadata = None
        expired_session_cookie = (
            "Set-Cookie",
            "%s=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax; Secure" %
            AUTH_SESSION_COOKIE_NAME,
        )
        return self._send(
            200,
            render_synology_logout_page(metadata),
            "text/html; charset=utf-8",
            headers=[
                expired_session_cookie,
                self._clear_oidc_state_cookie(),
                ("Clear-Site-Data", '"cache"'),
            ],
        )

    def do_GET(self):
        self._set_device_context()
        path = urlsplit(self.path).path
        if AUTH_MODE == "oidc" and path == "/login":
            if self._current_auth_session():
                return self._redirect("/")
            try:
                body = (STATIC / "login.html").read_bytes()
                return self._send(200, body, "text/html; charset=utf-8")
            except OSError:
                return self._send(500, b"Sign-in page is missing", "text/plain; charset=utf-8")
        if AUTH_MODE == "oidc" and path == "/auth/login":
            return self._oidc_login()
        if AUTH_MODE == "oidc" and path == "/auth/callback":
            return self._oidc_callback()
        if not self._require_auth(path):
            return
        logout_control = (
            '<form method="post" action="/auth/logout">'
            '<button id="logout-button" class="action-button icon-button" type="submit" '
            'aria-label="Sign out of DSM" title="Sign out of DSM">'
            '<svg viewBox="0 0 24 24" role="img" aria-hidden="true">'
            '<path d="M14 3H6.5A1.5 1.5 0 0 0 5 4.5v15A1.5 1.5 0 0 0 6.5 21H14" '
            'fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>'
            '<path d="M11 12h9m0 0-3.5-3.5M20 12l-3.5 3.5" fill="none" '
            'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>'
            '</svg></button></form>'
            if AUTH_MODE in ("oidc", "dsm") else ""
        )
        if path == "/":
            try:
                body = (STATIC / "index.html").read_text(encoding="utf-8")
                body = body.replace("__HOME_GALLERY_MODE__", "home")
                body = body.replace("__HOME_GALLERY_LOGOUT_CONTROL__", logout_control).encode("utf-8")
                return self._send(200, body, "text/html; charset=utf-8")
            except OSError:
                return self._send(500, b"Page is missing", "text/plain; charset=utf-8")
        if path in ("/photos", "/weather"):
            try:
                mode = "photos" if path == "/photos" else "weather"
                body = (STATIC / "index.html").read_text(encoding="utf-8")
                body = body.replace("__HOME_GALLERY_MODE__", mode)
                body = body.replace("__HOME_GALLERY_LOGOUT_CONTROL__", logout_control).encode("utf-8")
                return self._send(200, body, "text/html; charset=utf-8")
            except OSError:
                return self._send(500, b"Page is missing", "text/plain; charset=utf-8")
        if path == "/settings":
            try:
                page = (STATIC / "settings.html").read_text(encoding="utf-8")
                body = page.replace("__HOME_GALLERY_LOGOUT_CONTROL__", logout_control).encode("utf-8")
                return self._send(200, body, "text/html; charset=utf-8")
            except OSError:
                return self._send(500, b"Settings page is missing", "text/plain; charset=utf-8")
        if path == PACKAGE_SETTINGS_PATH:
            if not self._require_package_admin():
                return
            try:
                body = (STATIC / "package-settings.html").read_bytes()
                return self._send(200, body, "text/html; charset=utf-8")
            except OSError:
                return self._send(500, b"Package settings page is missing", "text/plain; charset=utf-8")
        if path == PACKAGE_SETTINGS_API_PATH:
            if not self._require_package_admin(api=True):
                return
            try:
                return self._send(200, json_bytes(package_settings()), "application/json; charset=utf-8")
            except (OSError, RuntimeError, ValueError):
                return self._send(500, json_bytes({"error": "Could not read package settings"}),
                                  "application/json; charset=utf-8")
        if path == "/api/config":
            settings = app_settings(self.profile_id)
            photo_source_selected = None
            if AUTH_MODE == "dsm":
                try:
                    self.photos.selected_source(self.profile_id)
                    photo_source_selected = True
                except RuntimeError:
                    photo_source_selected = False
            return self._send(200, json_bytes({
                "photoRotateSeconds": settings["PHOTO_ROTATE_SECONDS"],
                "photoShuffle": settings["PHOTO_SHUFFLE"],
                "photoIdleSeconds": settings["PHOTO_IDLE_SECONDS"],
                "weatherOnDemandSeconds": settings["WEATHER_ON_DEMAND_SECONDS"],
                "weatherPageUrl": settings["WEATHER_PAGE_URL"],
                "newsPageUrl": settings["NEWS_PAGE_URL"],
                "location": current_location(self.profile_id),
                "photoSourceSelected": photo_source_selected,
            }), "application/json; charset=utf-8")
        if path == "/api/settings":
            return self._send(200, json_bytes(app_settings(self.profile_id)), "application/json; charset=utf-8")
        if path == "/api/timezones":
            from zoneinfo import available_timezones
            zones = sorted(zone for zone in available_timezones()
                           if not zone.startswith(("posix/", "right/")))
            return self._send(200, json_bytes({"timezones": zones}), "application/json; charset=utf-8")
        if path == "/api/cities":
            query = parse_qs(urlsplit(self.path).query).get("q", [""])[0].strip()
            if len(query) < 2 or len(query) > 100:
                return self._send(400, json_bytes({"error": "Enter at least two characters to search"}),
                                  "application/json; charset=utf-8")
            try:
                response = requests.get("https://geocoding-api.open-meteo.com/v1/search", params={
                    "name": query, "count": 10, "language": "en", "format": "json",
                }, timeout=12)
                response.raise_for_status()
                results = response.json().get("results") or []
                cities = [{
                    "id": result.get("id"),
                    "name": result.get("name", ""),
                    "admin1": result.get("admin1", ""),
                    "country": result.get("country", ""),
                    "latitude": result.get("latitude"),
                    "longitude": result.get("longitude"),
                    "timezone": result.get("timezone", ""),
                } for result in results if result.get("name") and
                    result.get("latitude") is not None and result.get("longitude") is not None]
                return self._send(200, json_bytes({"cities": cities}), "application/json; charset=utf-8")
            except Exception:
                LOG.error("Could not search weather locations (%s)", "request failure")
                return self._send(502, json_bytes({"error": "Location search is temporarily unavailable"}),
                                  "application/json; charset=utf-8")
        if path == "/api/albums":
            albums_error = None
            try:
                try:
                    albums = self.photos.list_albums()
                except Exception as exc:
                    if AUTH_MODE != "dsm":
                        raise
                    LOG.warning("Could not list Synology albums for the DSM session (%s)", type(exc).__name__)
                    albums = []
                    albums_error = (
                        str(exc) if isinstance(exc, RuntimeError)
                        else "Synology album listing is temporarily unavailable"
                    )
                try:
                    selected = self.photos.selected_album(self.profile_id)
                except RuntimeError:
                    selected = None
                try:
                    selected_source = self.photos.selected_source(self.profile_id)
                except RuntimeError:
                    selected_source = None
                public_albums = [public_album(album) for album in albums]
                public_selected = public_album(selected) if selected else None
                return self._send(200, json_bytes({
                    "albums": public_albums,
                    "selected": public_selected,
                    "selected_source": public_photo_source(selected_source) if selected_source else None,
                    "dsm_mode": AUTH_MODE == "dsm",
                    "albums_error": albums_error,
                }),
                                  "application/json; charset=utf-8")
            except Exception as exc:
                LOG.error("Could not list Synology albums (%s)", type(exc).__name__)
                message = str(exc) if isinstance(exc, RuntimeError) else "Synology request failed"
                return self._send(502, json_bytes({"error": message}), "application/json; charset=utf-8")
        if path == "/api/folders":
            if AUTH_MODE != "dsm":
                return self._send(404, json_bytes({"error": "Directory browsing is available in the native DSM package"}),
                                  "application/json; charset=utf-8")
            parent_id = parse_qs(urlsplit(self.path).query).get("parent_id", ["0"])[0]
            try:
                folders = self.photos.list_folders(parent_id)
                return self._send(200, json_bytes({"folders": folders, "parent_id": parent_id}),
                                  "application/json; charset=utf-8")
            except ValueError as exc:
                return self._send(400, json_bytes({"error": str(exc)}), "application/json; charset=utf-8")
            except Exception as exc:
                LOG.error("Could not list Synology Photos directories (%s)", type(exc).__name__)
                message = str(exc) if isinstance(exc, RuntimeError) else "Synology directory request failed"
                return self._send(502, json_bytes({"error": message}), "application/json; charset=utf-8")
        if path == "/api/file-browser":
            if AUTH_MODE != "dsm":
                return self._send(404, json_bytes({"error": "File browsing is available in the native DSM package"}),
                                  "application/json; charset=utf-8")
            requested_path = parse_qs(
                urlsplit(self.path).query,
                keep_blank_values=True,
            ).get("path", [""])[0]
            try:
                entries = self.photos.list_file_station(requested_path or None)
                return self._send(200, json_bytes({
                    "entries": entries,
                    "path": requested_path,
                }), "application/json; charset=utf-8")
            except ValueError as exc:
                return self._send(400, json_bytes({"error": str(exc)}), "application/json; charset=utf-8")
            except Exception as exc:
                LOG.error("Could not list DSM shared-folder contents (%s)", type(exc).__name__)
                message = str(exc) if isinstance(exc, RuntimeError) else "DSM file listing is temporarily unavailable"
                return self._send(502, json_bytes({"error": message}), "application/json; charset=utf-8")
        if path == "/api/photos":
            requested_index = parse_qs(urlsplit(self.path).query).get("index")
            if requested_index:
                try:
                    requested_index = int(requested_index[0])
                    if requested_index < 0:
                        raise ValueError
                except (TypeError, ValueError):
                    return self._send(400, json_bytes({"error": "Photo index must be a non-negative whole number"}),
                                      "application/json; charset=utf-8")
            try:
                items = self.photos.album_items(self.profile_id)
                chosen_index = secrets.randbelow(len(items)) if requested_index is None else requested_index % len(items)
                chosen = items[chosen_index]
                selected_source = self.photos.selected_source(self.profile_id)
                public_items = [{
                    "url": "/image/%s/%s" % (chosen["id"], chosen["cache_key"]),
                    "info_url": (
                        "" if selected_source["type"] == "filesystem"
                        else "/api/photo-info/%s" % chosen["item_id"]
                    ),
                    "filename": chosen.get("filename", ""),
                }]
                return self._send(200, json_bytes({
                    "photos": public_items, "index": chosen_index, "count": len(items),
                    "source_diagnostics": self.photos.album_items_diagnostics(self.profile_id),
                }), "application/json; charset=utf-8")
            except Exception as exc:
                # Requests exceptions may include API URLs containing DSM session tokens.
                LOG.error("Could not load the configured Synology photo source (%s)", type(exc).__name__)
                safe_message = str(exc) if isinstance(exc, RuntimeError) else "Synology request failed"
                return self._send(502, json_bytes({"error": safe_message}), "application/json; charset=utf-8")
        if path.startswith("/api/photo-info/"):
            parts = path.strip("/").split("/")
            if len(parts) != 3 or not parts[2].isdigit():
                return self._send(404, b"Not found", "text/plain; charset=utf-8")
            try:
                info = self.photos.photo_info(parts[2], self.profile_id)
                return self._send(200, json_bytes(info), "application/json; charset=utf-8")
            except FileNotFoundError as exc:
                return self._send(404, json_bytes({"error": str(exc)}),
                                  "application/json; charset=utf-8")
            except Exception as exc:
                LOG.error("Could not load photo details (%s)", type(exc).__name__)
                return self._send(502, json_bytes({"error": "Photo details are temporarily unavailable"}),
                                  "application/json; charset=utf-8")
        if path == "/api/weather":
            try:
                return self._send(200, json_bytes(get_weather(self.profile_id)), "application/json; charset=utf-8")
            except Exception:
                LOG.error("Could not load weather (%s)", "request failure")
                return self._send(502, json_bytes({"error": "Weather service is temporarily unavailable"}),
                                  "application/json; charset=utf-8")
        if path.startswith("/image/"):
            parts = path.strip("/").split("/")
            if len(parts) != 3:
                return self._send(404, b"Not found", "text/plain; charset=utf-8")
            try:
                body, mime = self.photos.thumbnail(parts[1], parts[2], self.profile_id)
                return self._send(200, body, mime, "private, no-store")
            except FileNotFoundError:
                return self._send(404, b"Photo not found", "text/plain; charset=utf-8")
            except Exception:
                # Do not log the failed URL: Synology includes session tokens in API query parameters.
                LOG.error("Could not retrieve photo thumbnail (%s)", "request failure")
                return self._send(502, b"Photo temporarily unavailable", "text/plain; charset=utf-8")
        return self._send(404, b"Not found", "text/plain; charset=utf-8")

    def do_POST(self):
        self._set_device_context()
        path = urlsplit(self.path).path
        if AUTH_MODE in ("oidc", "dsm") and not self._same_origin_post():
            return self._send(403, b"Invalid request origin", "text/plain; charset=utf-8")
        if path == "/auth/logout":
            return self._logout()
        if not self._require_auth(path):
            return
        if path == PACKAGE_SETTINGS_API_PATH:
            if not self._require_package_admin(api=True):
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > 8192:
                    raise ValueError("Package settings request is too large")
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError("Package settings request must be a JSON object")
                result = save_package_settings(payload.get("launch_url"), payload.get("port"))
                return self._send(200, json_bytes(result), "application/json; charset=utf-8")
            except ValueError as exc:
                return self._send(400, json_bytes({"error": str(exc)}), "application/json; charset=utf-8")
            except (OSError, RuntimeError):
                return self._send(500, json_bytes({"error": "Could not save package settings"}),
                                  "application/json; charset=utf-8")
        if path == "/api/album-selection":
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 4096)
                payload = json.loads(self.rfile.read(length))
                selected = self.photos.save_album(payload.get("id"), payload.get("scope"), self.profile_id)
                return self._send(200, json_bytes({"ok": True, "selected": public_album(selected)}),
                                  "application/json; charset=utf-8")
            except Exception as exc:
                message = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else "Could not save album selection"
                return self._send(400, json_bytes({"error": message}), "application/json; charset=utf-8")
        if path == "/api/folder-selection":
            if AUTH_MODE != "dsm":
                return self._send(404, json_bytes({"error": "Directory selection is available in the native DSM package"}),
                                  "application/json; charset=utf-8")
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 4096)
                payload = json.loads(self.rfile.read(length))
                selected = self.photos.save_folder(
                    payload.get("id"),
                    payload.get("parent_id", "0"),
                    self.profile_id,
                    payload.get("path"),
                )
                return self._send(200, json_bytes({"ok": True, "selected": public_photo_source(selected)}),
                                  "application/json; charset=utf-8")
            except Exception as exc:
                if isinstance(exc, ValueError):
                    return self._send(400, json_bytes({"error": str(exc)}), "application/json; charset=utf-8")
                LOG.error("Could not save Synology Photos directory selection (%s)", type(exc).__name__)
                return self._send(502, json_bytes({"error": "Could not verify the selected directory"}),
                                  "application/json; charset=utf-8")
        if path == "/api/file-selection":
            if AUTH_MODE != "dsm":
                return self._send(404, json_bytes({"error": "File Station selection is available in the native DSM package"}),
                                  "application/json; charset=utf-8")
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 4096)
                payload = json.loads(self.rfile.read(length))
                selected = self.photos.save_file_station_folder(
                    payload.get("path"),
                    self.profile_id,
                    payload.get("include_subdirectories"),
                )
                return self._send(200, json_bytes({
                    "ok": True,
                    "selected": public_photo_source(selected),
                }), "application/json; charset=utf-8")
            except ValueError as exc:
                return self._send(400, json_bytes({"error": str(exc)}), "application/json; charset=utf-8")
            except Exception as exc:
                LOG.error("Could not save DSM shared-folder selection (%s)", type(exc).__name__)
                return self._send(502, json_bytes({"error": "Could not verify the selected shared folder"}),
                                  "application/json; charset=utf-8")
        if path == "/api/settings":
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 4096)
                payload = json.loads(self.rfile.read(length))
                settings = validate_settings(payload)
                old_location = current_location(self.profile_id)
                write_device_json(self.profile_id, "settings.json", settings)
                with _weather_lock:
                    _weather_cache.pop(self.profile_id, None)
                new_location = current_location(self.profile_id)
                if new_location and (
                    not old_location
                    or coordinate_key(new_location) != coordinate_key(old_location)
                    or bool(old_location.get("city")) != bool(new_location.get("city"))
                ):
                    queue_city_lookup(new_location, self.profile_id)
                return self._send(200, json_bytes({"ok": True, "settings": settings}),
                                  "application/json; charset=utf-8")
            except Exception as exc:
                message = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else "Could not save settings"
                return self._send(400, json_bytes({"error": message}), "application/json; charset=utf-8")
        if path == "/api/device/reset":
            try:
                with _device_data_lock:
                    for filename in ("settings.json", "album_selection.json", "photo_source.json", "location.json"):
                        try:
                            device_file(self.profile_id, filename).unlink()
                        except FileNotFoundError:
                            pass
                with self.photos._cache_lock:
                    self.photos._items_cache.pop(self.profile_id, None)
                with _weather_lock:
                    _weather_cache.pop(self.profile_id, None)
                return self._send(200, json_bytes({"ok": True}), "application/json; charset=utf-8")
            except Exception:
                return self._send(500, json_bytes({"error": "Could not reset this device's settings"}),
                                  "application/json; charset=utf-8")
        if path != "/api/location":
            return self._send(404, b"Not found", "text/plain; charset=utf-8")
        try:
            length = min(int(self.headers.get("Content-Length", "0")), 4096)
            payload = json.loads(self.rfile.read(length))
            latitude = float(payload["latitude"])
            longitude = float(payload["longitude"])
            if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
                raise ValueError("Coordinates outside valid range")
            location = {"latitude": round(latitude, 5), "longitude": round(longitude, 5),
                        "label": app_settings(self.profile_id)["WEATHER_LOCATION_LABEL"]}
            write_device_json(self.profile_id, "location.json", location)
            with _weather_lock:
                _weather_cache.pop(self.profile_id, None)
            queue_city_lookup(location, self.profile_id)
            return self._send(200, json_bytes({"ok": True, "label": location["label"]}), "application/json; charset=utf-8")
        except Exception as exc:
            return self._send(400, json_bytes({"error": str(exc)}), "application/json; charset=utf-8")


def write_desktop_configuration(launch_url, ui_config_path):
    atomic_write_json(ui_config_path, package_desktop_configuration(launch_url), 0o644)


def package_configuration_paths():
    config_path_value = os.getenv("HOME_GALLERY_CONFIG_FILE", "").strip()
    ui_config_path_value = os.getenv("HOME_GALLERY_DSM_UI_CONFIG", "").strip()
    if not config_path_value or not ui_config_path_value:
        raise RuntimeError("Package configuration output paths are not set")
    return Path(config_path_value), Path(ui_config_path_value)


def package_settings():
    config_path_value = os.getenv("HOME_GALLERY_CONFIG_FILE", "").strip()
    if not config_path_value:
        raise RuntimeError("Package configuration path is not set")
    config_path = Path(config_path_value)
    config = read_package_configuration(config_path)
    launch_url = validate_package_launch_url(config.get("HOME_GALLERY_LAUNCH_URL", ""))
    port = validate_package_port(config.get("PORT", ""))
    return {
        "launch_url": launch_url,
        "port": port,
        "bind_address": config.get("HOME_GALLERY_BIND_ADDRESS", "127.0.0.1"),
    }


def save_package_settings(launch_url, port_value):
    if AUTH_MODE != "dsm":
        raise RuntimeError("The native Synology package requires DSM-session authentication")
    config_path, ui_config_path = package_configuration_paths()
    launch_url = validate_package_launch_url(launch_url)
    port = validate_package_port(port_value)
    config = read_package_configuration(config_path)
    current_port = validate_package_port(config.get("PORT", ""))
    if port != current_port and not package_port_available(port):
        raise ValueError("The requested Home Gallery port is already in use")
    current_url = config.get("HOME_GALLERY_LAUNCH_URL", "")
    current_dsm_host = urlsplit(config.get("SYNOLOGY_URL", "")).hostname
    launch_host = urlsplit(launch_url).hostname or ""
    if current_dsm_host and launch_host.casefold() != current_dsm_host.casefold():
        raise ValueError("Home Gallery URL must use the same hostname as DSM")
    config["HOME_GALLERY_BIND_ADDRESS"] = "127.0.0.1"
    config["HOME_GALLERY_LAUNCH_URL"] = launch_url
    config["PORT"] = str(port)
    config["SYNOLOGY_URL"] = package_dsm_url(launch_url, config.get("SYNOLOGY_URL", ""))
    config["SYNOLOGY_API_URL"] = ""
    for name in (
        "SYNOLOGY_USERNAME",
        "SYNOLOGY_PASSWORD",
        "AUTH_SESSION_SECONDS",
        "OIDC_DISCOVERY_URL",
        "OIDC_CLIENT_ID",
        "OIDC_CLIENT_SECRET",
        "OIDC_REDIRECT_URI",
        "OIDC_SCOPES",
        "OIDC_ALLOWED_USERS",
    ):
        config.pop(name, None)
    atomic_write_json(config_path, config, 0o600)
    shortcut_synced = True
    try:
        write_desktop_configuration(launch_url, ui_config_path)
    except OSError as exc:
        # Package Center may keep target/ui root-owned. start-stop-status retries
        # this write during the administrator's required package restart.
        LOG.warning("Could not update the DSM desktop shortcut (%s)", type(exc).__name__)
        shortcut_synced = False
    return {
        "launch_url": launch_url,
        "port": port,
        "bind_address": "127.0.0.1",
        "restart_required": current_url != launch_url or current_port != port,
        "shortcut_synced": shortcut_synced,
    }


def sync_package_ui_configuration():
    config_path, ui_config_path = package_configuration_paths()
    config = read_package_configuration(config_path)
    launch_url = validate_package_launch_url(config.get("HOME_GALLERY_LAUNCH_URL", ""))
    write_desktop_configuration(launch_url, ui_config_path)
    print("Home Gallery desktop configuration synchronized.")


def write_package_configuration():
    config_path, ui_config_path = package_configuration_paths()
    launch_url = validate_package_launch_url(os.getenv("HOME_GALLERY_LAUNCH_URL", ""))
    if AUTH_MODE != "dsm":
        raise RuntimeError("The native Synology package requires DSM-session authentication")
    if os.getenv("HOME_GALLERY_BIND_ADDRESS", "127.0.0.1") != "127.0.0.1":
        raise RuntimeError("The native Home Gallery package must bind to 127.0.0.1")
    validate_package_port(PORT)
    validate_auth_configuration()
    config = {name: os.environ[name] for name in PACKAGE_CONFIG_ENV_KEYS if name in os.environ}
    config["HOME_GALLERY_LAUNCH_URL"] = launch_url
    config["HOME_GALLERY_BIND_ADDRESS"] = "127.0.0.1"
    config["PORT"] = str(PORT)
    for name in (
        "SYNOLOGY_USERNAME",
        "SYNOLOGY_PASSWORD",
        "AUTH_SESSION_SECONDS",
        "OIDC_DISCOVERY_URL",
        "OIDC_CLIENT_ID",
        "OIDC_CLIENT_SECRET",
        "OIDC_REDIRECT_URI",
        "OIDC_SCOPES",
        "OIDC_ALLOWED_USERS",
    ):
        config.pop(name, None)
    atomic_write_json(config_path, config, 0o600)
    write_desktop_configuration(launch_url, ui_config_path)
    print("Home Gallery package configuration saved.")


def run_server():
    validate_auth_configuration()
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    bind_address = os.getenv("HOME_GALLERY_BIND_ADDRESS", "127.0.0.1")
    LOG.info("Starting Home Gallery on %s:%s", bind_address, PORT)
    try:
        ThreadingHTTPServer((bind_address, PORT), Handler).serve_forever()
    except OSError as exc:
        LOG.error(
            "Could not bind Home Gallery to %s:%s; the port may already be in use: %s",
            bind_address,
            PORT,
            exc,
        )
        raise SystemExit(1) from exc


if __name__ == "__main__":
    if sys.argv[1:] == ["--write-package-config"]:
        write_package_configuration()
    elif sys.argv[1:] == ["--sync-package-ui"]:
        sync_package_ui_configuration()
    else:
        run_server()
