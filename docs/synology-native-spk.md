# Native Synology Home Gallery package

The native SPK runs Home Gallery directly as a DSM package service. It is a separate installation option from Docker and the lightweight launcher package; it does not replace or modify either one.

## Architecture and build

The first native package targets DSM 7 and generic `x86_64` NAS models. This includes the DS218+ and other compatible x86_64 models; the package is not tied to one model. ARM architectures will need separate builds and validation before they are supported.

The SPK bundles Home Gallery, its Python runtime, and dependencies in a self-contained executable. DSM runs the service as the package user (`run-as: package`), without requiring a separately installed Python package. GitHub Actions builds and validates the package on pushes, pull requests, and version tags. Version tags such as `v1.2.3` attach both the native SPK and launcher SPK to the GitHub release.

The local build uses Docker or Podman to compile in a pinned manylinux environment compatible with DSM's older glibc:

```bash
bash scripts/build_native_runtime.sh 1.2.3 x86_64
```

It writes `dist/homegallery-1.2.3-x86_64.spk`. A normal Linux-host PyInstaller build may require a newer glibc than DSM provides; use the script or the GitHub workflow.

Use the [native SPK qualification matrix](synology-native-spk-qualification.md) to reproduce the host checks and complete the DSM hardware test procedure before expanding support.

## Per-user DSM and Photos access

The native package uses the current DSM user's authenticated session for Synology Photos and File Station API requests. Users sign in to DSM, then open Home Gallery from the DSM desktop shortcut. Home Gallery does not store a shared Photos username/password; DSM applies that user's own permissions. Before testing, enable **Synology Photos** and **File Station** for each intended DSM user under **Control Panel → User & Group → Applications**, and grant read/list access to the relevant folders. On first use, the slideshow defaults to that user's **Personal Photos** root (Synology Photos folder ID `0`), including its subdirectories. In `/settings`, the user can choose an accessible album or browse File Station shared folders. The File Station browser shows directories and browser-native AVIF, BMP, GIF, JPEG, PNG, and WebP files; choosing a File Station folder displays those original files without Synology Photos thumbnail conversion. **Include subdirectories** is enabled by default for File Station selections and can be disabled to limit the slideshow to images directly inside the selected folder. DSM permissions still control which folders can be listed and downloaded.

The installer detects DSM's configured HTTPS port and configures the Photos API at `https://<DSM hostname>:<DSM HTTPS port>/webapi`. API requests use HTTPS with certificate verification enabled, and the NAS must be able to resolve and reach that DSM hostname. The browser-facing reverse-proxy hostname must be the same hostname used for DSM sign-in so DSM sends the session cookie to Home Gallery. The native listener defaults to TCP port `3081` and can be changed in the install or upgrade wizard or later from the administrator-only package settings page; it always binds to `127.0.0.1`.

You must create a **manual DSM Login Portal reverse-proxy rule** before opening Home Gallery. The browser-facing URL must use the **same hostname as DSM** and an explicit HTTPS port. A different FQDN cannot receive DSM's hostname-scoped session cookie in the current authentication design.

For example:

| Purpose | Example |
|---|---|
| DSM browser URL | `https://nas.example.net:5001` |
| Home Gallery browser URL | `https://nas.example.net:7443` (example only; an explicit port is required) |
| Internal Photos API URL | `https://nas.example.net:5001/webapi` |
| Local native listener | `127.0.0.1:<selected port>` (default `3081`) |

The package does **not** create the reverse-proxy rule. Create it before installing or opening Home Gallery:

1. Open **Control Panel → Login Portal → Advanced → Reverse Proxy** and click **Create**.
2. Give the rule a description such as `Home Gallery`.
3. For the **source**, choose `HTTPS`, enter the **same DSM FQDN** (for example `nas.home.itdove.com`), and choose an unused HTTPS port (for example `7443`). Do not use a different FQDN because DSM's session cookie is hostname-scoped.
4. For the **destination**, choose `HTTP`, enter `127.0.0.1` (or `localhost`), and enter the local listener port selected in the SPK wizard (default `3081`). Use the root path `/`.
5. Save the rule and ensure the reverse proxy forwards the incoming `Cookie` header unchanged. If the package settings page later changes the local port, edit this destination before restarting Home Gallery.
6. Open the resulting URL, for example `https://nas.home.itdove.com:7443`, and enter that exact URL in the SPK installer.

Keep the native listener bound to `127.0.0.1`; the selected port is NAS-local and is not a public endpoint. Following [DSM's package port-resource guidance](https://help.synology.com/developer-guide/resource_acquisition/port_config.html), the SPK declares the listener through `conf/resource`'s `port-config` worker with `port_forward="no"`. The package updates that protocol file when the wizard or package settings page changes the port, so DSM's package metadata stays aligned with the service.

### Change package settings after installation

DSM does not provide a persistent post-install form for this package's native web service, so the SPK adds **Home Gallery Package Settings** to the DSM desktop. DSM marks the shortcut administrator-only, and the Home Gallery server independently checks the signed-in DSM user's `administrators` group before serving the page or accepting its API requests. Non-administrators receive `403` even if they know the URL.

The page edits only the package configuration file. It accepts an explicit HTTPS reverse-proxy URL and a TCP port from `1024` through `65535`; the bind address is fixed to `127.0.0.1` and cannot be edited. Writes are atomic and use restrictive permissions. Browser profiles, photo selections, and other user data are not read or modified.

Changing the URL updates the DSM desktop shortcut immediately when the package target is writable; the package start script retries the update during the required restart if DSM keeps that file root-owned. Changing either value requires an administrator to stop and start Home Gallery in Package Center. When the local port changes, update the Login Portal reverse-proxy destination to `127.0.0.1:<new port>` before starting the package. The page reports these restart and reverse-proxy steps instead of silently exposing a new listener.

### Assign the HTTPS certificate

The reverse-proxy hostname must have a certificate assigned in DSM:

1. Open **Control Panel → Security → Certificate**.
2. Select **Settings**.
3. Find the certificate that covers the reverse-proxy FQDN and assign it to the relevant DSM/Login Portal service.
4. A wildcard certificate can be used, for example `*.home.itdove.com` covers `nas.home.itdove.com`; the URL must still use the same DSM hostname, not a different covered subdomain.
5. Ensure the client DNS name resolves to the NAS and verify the URL has no certificate warning before testing Home Gallery.

The certificate name must match the hostname in the browser-facing Home Gallery URL. A certificate assigned only to a different hostname, or a self-signed certificate that the client does not trust, will cause HTTPS and DSM API session validation failures.

Install and test alongside Docker:

1. Leave the current Docker deployment and reverse proxy unchanged.
2. In **Package Center → Manual Install**, select the native `.spk`.
3. Enter the exact browser-facing reverse-proxy URL, including its HTTPS port, in the installer.
4. Grant each intended DSM user permission to use Synology Photos and File Station, plus read/list access to the relevant folders, as described above.
5. Leave **Run after installation** checked so DSM starts the service and exposes its desktop shortcuts. The package settings shortcut is visible only to DSM administrators.
6. Sign in to DSM as a user with Synology Photos and File Station enabled, open Home Gallery through the reverse-proxy URL, and verify the slideshow starts from that user's Personal Photos. In settings, optionally choose an album or browse shared folders; verify the user can only list and display files allowed by that user's DSM permissions. Repeat with another DSM user who has different permissions.
7. To change package-wide settings later, open **Home Gallery Package Settings** as a DSM administrator. Save the URL or port, update the reverse-proxy destination if the port changed, then stop and start Home Gallery from Package Center.

On each request, Home Gallery uses the DSM session cookie supplied by the browser to authenticate its DSM HTTPS Photos API request. It keeps the session cookie and SynoToken only in server memory, evicting them about five minutes after inactivity (with a one-minute cleanup interval) or on process restart; neither is written to package configuration or logs. API requests continue to fail closed with `401` when the session is missing or invalid.

The native settings page includes **Sign out**. It asks DSM to invalidate the current `webui` session, clears Home Gallery's browser cookie, and returns to the DSM-session sign-in page. Use it before leaving a shared or public browser.

This is DSM-session authentication, not an OIDC username-to-service-account mapping. The Photos API receives the signed-in user's DSM session and enforces that user's album access. The optional OIDC flow described for Docker is separate.

## Data, upgrades, and rollback

The native service stores browser profiles and server caches separately from Docker, under the package's DSM package-variable directory. Profiles are isolated by DSM user and browser. Existing Docker profiles are not modified or migrated automatically; a new native install starts with its own profiles. Keep the Docker deployment until the native package has been validated.

Stopping or uninstalling the native package does not stop or remove the Docker deployment. Uninstalling the native SPK leaves its package data in place so it can be recovered or reused; remove that data manually only after confirming it is no longer needed. The DSM API endpoint and listener settings are reused during package upgrades.

## Current limits

- The native package is experimental until installed and exercised on supported NAS hardware.
- The first build is x86_64 only. DSM version alone does not make an x86_64 executable compatible with ARM hardware.
- DSM cookie forwarding, HTTPS API access, and Synology Photos token behavior must be confirmed on the target DSM/Photos version before relying on per-user access.
- The package adds DSM desktop shortcuts, not a native DSM app window. The main shortcut is visible to all DSM users for per-user photo access; the separate package settings shortcut is administrator-only and is also protected by a server-side DSM administrator check.
- DSM's **Control Panel → Login Portal → Applications** list is separate from package desktop shortcuts. Configure the Gallery endpoint under **Login Portal → Advanced → Reverse Proxy**; the package does not register a DSM Web Service alias.
- The listener is loopback-only at `127.0.0.1` and defaults to port `3081`. The installer and upgrade scripts reject a selected port reported as occupied by DSM's `servicetool` or by a listening local service, including Docker. If a race occurs after the check, startup fails with a bind error in the package log; it never falls back to an externally reachable address or silently selects another port. Docker Compose defaults to host port `3080`, so the two deployments can run side by side without changes. If Docker has been configured to use the selected native port, stop or reconfigure Docker first.
- The reverse-proxy hostname must match the DSM hostname, resolve to the NAS, and have a trusted DSM certificate; do not bypass TLS verification.
- Synology Photos and File Station APIs, including original-file downloads, should be tested on the target DSM version before relying on them. File Station browsing is limited to DSM shared folders, not an unrestricted filesystem-root browser; DSM permissions and File Station download restrictions apply.
