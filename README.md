# Home Gallery

A small LAN web page for the Galaxy Tab 2, a TV browser, or another browser. `/` runs a photo slideshow with optional shuffle and previous/next buttons; the weather page appears on demand for 30 seconds, with a Back to photos button to return sooner. After 30 seconds without interaction, photo controls hide and the image expands to fill the screen. `/photos` shows photos only, and `/weather` is a standalone weather page with a back button to the photos. Docker keeps Synology credentials server-side; the native DSM package uses the signed-in user's DSM session.

Source code and issue tracker: [itdove/home-gallery](https://github.com/itdove/home-gallery).

## Security and safety disclaimer

**Home Gallery is a convenience application, not a security product, backup
solution, or guarantee against data loss or system failure.** Bugs, unexpected
input, DSM or Synology Photos API changes, misconfiguration, compromised
credentials, and infrastructure failures may cause unexpected behavior.

The native package is designed to use the signed-in DSM user's permissions and
does not intentionally provide destructive Photos or File Station operations.
Maintain current NAS backups, review permissions, keep DSM and Synology
packages updated, and restrict access to trusted networks or reverse proxies.

Home Gallery is independent software and is not affiliated with or endorsed by
Synology Inc. It is provided under the Apache License 2.0 without warranties to
the maximum extent permitted by law. Support is available at
`support@itdove.com` and GitHub Discussions.

This notice does not exclude or limit any liability or rights that cannot legally
be excluded or limited.

## Distribution target

The intended NAS package distribution target is [SynoCommunity](https://synocommunity.com/),
not the official Synology Package Center certification program. SynoCommunity
requires a package recipe and review in its [`spksrc`](https://github.com/SynoCommunity/spksrc)
repository; the custom SPK builder in this repository remains useful for local
validation and GitHub release artifacts but is not itself a SynoCommunity
package submission.

See [SynoCommunity target](docs/synocommunity-target.md) for the migration gaps
and submission plan.

## Current shape

- The `/settings` page configures weather/slideshow options and lets you search for and select a city. Docker mode lists personal and privately shared albums for its configured Synology account; the native DSM package lets each signed-in user browse their accessible directories or choose an album. Settings, selected photo source, and saved tablet location are stored server-side under `data/devices/`, separately for each browser profile.
- The app assigns each browser a random persistent preferences cookie ID; browsers cannot provide a MAC address or other reliable hardware ID. Clearing that browser's cookies creates a new profile. The Settings page's **Reset this device to defaults** button resets only the current profile. This preferences cookie is not an authentication mechanism; the native package separately requires a valid DSM session.
- In Docker mode, authentication is off by default (`AUTH_MODE=none`) to preserve the existing setup; anyone who can reach the service can view its configured album. Optionally set `AUTH_MODE=oidc` to require Synology SSO on the gallery, settings, APIs, and image proxy. The OIDC client secret stays in the server's `.env`; the browser receives only an opaque, short-lived session cookie. The native DSM package always requires the current DSM session.
- Photo HTTP responses use `Cache-Control: private, no-store`, so a compliant browser should not retain them in its HTTP cache. The server-side album/weather caches remain enabled; they do not store the photo image bytes. This cannot remove images already displayed, screenshotted, or explicitly saved by a user.
- On the first request after upgrading from the former single-profile setup, the first browser to visit inherits the saved settings, album, and location. Other browser profiles start from defaults.
- In Docker mode, `SYNOLOGY_ALBUM_NAME` and `SYNOLOGY_ALBUM_SCOPE` optionally select a default album only when there is no saved choice. They do not filter album discovery: `/settings` lists all personal albums and albums shared with the configured Synology user. In native DSM mode, the album list and directory browser use only sources available through that user's own DSM session.
- Docker mode logs in to DSM and proxies Synology thumbnails; the native DSM package proxies requests using the signed-in user's DSM session.
- The slideshow's photo-information drawer fetches capture time, GPS/address, resolution, description, and EXIF details on demand from Synology Photos. The Photos item-detail API is undocumented and may vary by DSM/Photos version; photo metadata does not use an external geocoder.
- Weather is fetched by the Home Gallery service from Open-Meteo. Location priority is configured latitude/longitude, a selected city, then that browser profile's saved tablet GPS coordinates.
- The gallery advances to the next photo every minute by default, with shuffle enabled and previous/next controls. After 30 seconds without interaction, the controls hide and the image expands to fill the screen; touching or interacting with the screen reveals them again. Opening weather from the gallery returns to photos after 30 seconds unless the Back to photos button is pressed.
- `compose.yml` binds the service to `HOME_GALLERY_BIND_ADDRESS` (loopback by default) at port 3080. Set it to the NAS LAN address in `.env` for LAN access; it does not need to be committed.

Synology Photos uses an internal Web API. The app discovers the installed API versions at runtime; API behavior can still differ across DSM and Synology Photos releases.

## Docker Synology account and album access

For Docker deployments, create a dedicated **standard DSM user** for Home Gallery; do not make it an administrator. Grant it access to DSM and Synology Photos only, and leave other application privileges (such as File Station) disabled unless your DSM version requires them. The app uses this account to sign in to DSM and read photos through the Synology Photos API. The native package does not use this shared account.

The account can access either:

- A **personal album owned by that user**, or
- An album another user **privately shares with it** as a Viewer. Do not enable a public share link; Viewer access is sufficient and original-file download permission is not required.

In Docker mode, Home Gallery's `/settings` page lists both kinds of albums that the configured user can access. Select one there and save it; the selection persists in that browser's device profile under `data/devices/`.

## Optional Synology SSO for Docker deployments

Home Gallery can run without sign-in (`AUTH_MODE=none`, the default) or require Synology OIDC (`AUTH_MODE=oidc`). Authentication is configured on the server, not from the public settings page. See the anonymized [Synology SSO setup guide](docs/synology-sso.md) for DSM configuration, DNS, certificates, reverse proxy, OIDC registration, and deployment.

When OIDC is enabled, the callback, gallery pages, settings, APIs, and photo proxy all require a valid session. Home Gallery uses the authorization-code flow with PKCE S256, validates the ID-token signature and claims against the provider's JWKS, and issues an HttpOnly, Secure, SameSite=Lax session cookie. Sessions last 12 hours by default (`AUTH_SESSION_SECONDS` can be set from 300 seconds to 7 days); restarting the container signs everyone out. Missing or invalid OIDC configuration fails closed rather than silently disabling sign-in.

Use HTTPS from the browser to Home Gallery whenever authentication is enabled. Keep the container port firewalled from untrusted networks and bind it to loopback when a reverse proxy runs on the same host. The configured Synology Photos service account still fetches the photos; OIDC authentication does not automatically apply each viewer's personal Photos permissions. Signing out clears the Home Gallery session but not necessarily the separate Synology SSO session; on shared devices, also sign out of DSM/SSO or clear site data for the DSM hostname. Photo responses tell browsers not to cache them, while server-side album and weather caches remain enabled. No cache directive can prevent screenshots or deliberate downloads.

## Deploy a published image (NAS or another Docker host)

The GitHub Actions workflow in `.github/workflows/publish-image.yml` builds and publishes multi-architecture images to GitHub Container Registry (GHCR). Pushes to `main` publish the `main` tag; pushing a version tag such as `v1.2.3` publishes `v1.2.3` and `latest`. Pull requests build the image but do not publish it.

GHCR package visibility is separate from repository visibility. Once the image package is public, hosts can pull it without logging in. While it is private, run `sudo docker login ghcr.io --username <github-user>` on the deployment host and enter a GitHub token with `read:packages` permission when prompted. Do not put that token in `.env`.

## Optional Synology DSM launcher

The separate [Synology launcher package](docs/synology-launcher.md) adds a **Home Gallery** shortcut to the DSM desktop menu. Its GitHub Actions workflow builds a generic `.spk`; during manual installation, enter the Gallery's HTTPS URL. The launcher does not install or manage the Docker service and does not add Home Gallery to **Control Panel → Login Portal → Applications**.

## Optional native Synology package

The experimental [native Synology SPK](docs/synology-native-spk.md) runs Home Gallery as a DSM package service without Docker. The first build targets DSM 7 x86_64 models, including the DS218+ architecture family. It uses each signed-in DSM user's Synology Photos permissions, auto-detects DSM's HTTPS API port and calls the API over trusted HTTPS using DSM's hostname, defaults to the loopback-only local port `3081` for side-by-side testing, and leaves the Docker deployment untouched. The installer registers the selected TCP port with DSM and rejects ports already registered by DSM or held by a local service such as Docker. See the [native SPK qualification matrix](docs/synology-native-spk-qualification.md) for lifecycle results and required hardware validation.

1. Set up the DSM user and album access as described above.
2. Create a deployment directory on the NAS, such as `/volume1/docker/home-gallery`, and copy `compose.image.yml` into it. The same file works on another Docker Compose host.
3. Copy `.env.example` to `.env`. Set the Synology URL and dedicated username/password. For direct LAN HTTP access, set `HOME_GALLERY_BIND_ADDRESS` to the Docker host's LAN IP. If using an HTTPS reverse proxy on the same host, set it to `127.0.0.1` instead. Set `SYNOLOGY_VERIFY_TLS=true`; protect the file with `chmod 600 .env`.
4. Add the image to `.env`, replacing `<github-owner>` with the GitHub account or organization that owns the repository:

   ```dotenv
   HOME_GALLERY_IMAGE=ghcr.io/<github-owner>/home-gallery:main
   ```

   After publishing a version, you can pin to it instead, for example `ghcr.io/<github-owner>/home-gallery:v1.2.3`.
5. If the GHCR package is private, log in as described above. Then pull and start the container:

   ```bash
   sudo docker compose -f compose.image.yml pull
   sudo docker compose -f compose.image.yml up -d
   ```

6. Open `http://<DOCKER-HOST-LAN-IP>:3080/settings` for direct LAN access, or the configured HTTPS reverse-proxy URL, select an album, and save. Each browser profile's settings, selected album, and saved location persist in the local `data/` directory.

To update, pull the image again and recreate the container with the same `docker compose` file. The `data/` directory is preserved.

## Build from source on the NAS

1. Set up the DSM user and album access as described above.
2. Copy this directory to `/volume1/docker/home-gallery`.
3. Copy `.env.example` to `.env`, then set the NAS URL and dedicated username/password. For direct LAN HTTP access, set `HOME_GALLERY_BIND_ADDRESS` to the NAS LAN address; if a same-host HTTPS reverse proxy is used, set it to `127.0.0.1`. With the DSM HTTPS port (`:5001`), use `SYNOLOGY_API_PREFIX=/webapi`; use `/photo/webapi` only when using the Photos alias. Protect the file with `chmod 600 .env`.
4. Set `SYNOLOGY_VERIFY_TLS=true`. Use a NAS hostname that matches its TLS certificate when possible. If DSM uses a private CA, install that CA into the image rather than disabling certificate checks.
5. Start it from the directory with `sudo docker compose -f compose.yml up -d --build`.
6. Open `http://<NAS-LAN-IP>:3080/settings` for direct LAN access, or the configured HTTPS reverse-proxy URL, configure weather/slideshow settings, choose an album visible to the configured user, and save. Then open `/` for the gallery with on-demand weather, `/photos` for the photos-only page, or `/weather` for a standalone weather page.

The included Compose mapping is HTTP for the first LAN bring-up. Browser geolocation requires a secure HTTPS origin, so to capture each tablet's coordinates, put this service behind a trusted HTTPS reverse proxy that is reachable only from the LAN. Then allow location for that site in each tablet's browser. Otherwise, fill `WEATHER_LATITUDE` and `WEATHER_LONGITUDE` in `.env`. Tablet GPS coordinates are saved in that browser's `data/devices/<browser-id>/location.json`.

Album discovery and thumbnail retrieval use Synology's Photos API. If an album is missing, verify that it is shared with the dedicated account or owned by that account, and that Synology Photos is enabled for it. No password or session token should be pasted into chat or logs.

## Settings

| Setting | Default | Purpose |
|---|---:|---|
| `HOME_GALLERY_BIND_ADDRESS` | `127.0.0.1` | Host address Compose listens on; set to the NAS LAN address for LAN access |
| `HOME_GALLERY_PORT` | `3080` | Host port published by Compose; container listens internally on `8080` |
| `HOME_GALLERY_IMAGE` | required for `compose.image.yml` | GHCR image reference, such as `ghcr.io/<github-owner>/home-gallery:main` |
| `AUTH_MODE` | `none` | Authentication mode: `none` (existing behavior) or `oidc` (require Synology OIDC) |
| `OIDC_DISCOVERY_URL` | unset | Synology OIDC Well-Known URL; required for `AUTH_MODE=oidc` |
| `OIDC_CLIENT_ID` / `OIDC_CLIENT_SECRET` | unset | OIDC application credentials; required for `AUTH_MODE=oidc` |
| `OIDC_REDIRECT_URI` | unset | Exact HTTPS callback URI registered in Synology SSO |
| `OIDC_SCOPES` | `openid` | OIDC scopes; must include `openid` |
| `OIDC_ALLOWED_USERS` | unset | Optional comma-separated username/subject allowlist |
| `AUTH_SESSION_SECONDS` | `43200` | OIDC session lifetime, 300–604800 seconds |
| `WEATHER_LATITUDE` / `WEATHER_LONGITUDE` | unset | Optional fixed weather coordinates; otherwise use tablet location |
| `WEATHER_LOCATION_LABEL` | `Home` | Text shown above weather |
| `WEATHER_TIMEZONE` | `America/New_York` | Forecast timezone |
| `WEATHER_PAGE_URL` | unset | Optional custom weather page URL; blank uses the built-in forecast |
| `NEWS_PAGE_URL` | `https://www.reuters.com/world/` | URL opened by the slideshow's newspaper icon; blank hides the icon |
| `WEATHER_GEOCODER_URL` | Nominatim reverse endpoint | Nominatim-compatible endpoint used to resolve a city from coordinates |
| `PHOTO_ROTATE_SECONDS` | `60` | How often the slideshow advances |
| `PHOTO_IDLE_SECONDS` | `30` | Idle time before photo controls hide and the image expands; changeable in `/settings` |
| `WEATHER_ON_DEMAND_SECONDS` | `30` | How long the home page stays on weather before returning to photos |
| `PHOTO_REFRESH_SECONDS` | `900` | How often the server refreshes album metadata |
| `WEATHER_REFRESH_SECONDS` | `600` | Weather cache lifetime |

Weather and slideshow settings can be changed from `/settings` and are saved automatically; environment values provide initial defaults, and each browser's saved values are stored under `data/devices/<browser-id>/`. When configured, the weather icon and newspaper icon open their respective URLs in new browser tabs; blank custom weather URL uses the built-in forecast, while blank news URL hides the newspaper icon. Use **Reset this device to defaults** to clear that profile's settings, album selection, and saved GPS location. `HOME_GALLERY_PORT` is a Compose setting in `.env` for choosing the host port. City search uses Open-Meteo's Geocoding API (GeoNames data); if no city is selected, Nominatim reverse-geocodes configured or device GPS coordinates when first used and when they change. Reverse-geocoding results are cached in `data/city_cache.json`, coordinates are rounded to two decimals, and requests are limited to no more than one per second. The weather page credits [OpenStreetMap contributors](https://www.openstreetmap.org/copyright); the settings page links to Open-Meteo and GeoNames for city search attribution. Follow the [Nominatim usage policy](https://operations.osmfoundation.org/policies/nominatim/); coordinates are sent to the configured reverse-geocoding service. Synology's per-photo `address` metadata is used in the photo-information drawer when available, but Synology does not expose a confirmed general reverse-geocoding API for arbitrary weather coordinates. The built-in seven-day forecast uses Open-Meteo and requires outbound internet access from the container. Open-Meteo data is licensed CC BY 4.0 and the page includes the required attribution. Its free API is limited to non-commercial use and published rate limits; commercial use requires a suitable paid plan. See [Open-Meteo licence](https://open-meteo.com/en/licence) and [terms](https://open-meteo.com/en/terms).

## License

Home Gallery is licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE).
