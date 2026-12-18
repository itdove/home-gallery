# Native Synology Home Gallery package

The native SPK runs Home Gallery directly as a DSM package service. It is a separate installation option from Docker and the lightweight launcher package; it does not replace or modify either one.

## Architecture and build

The first native package targets DSM 7 and generic `x86_64` NAS models. This includes the DS218+ and other compatible x86_64 models; the package is not tied to one model. ARM architectures will need separate builds and validation before they are supported.

The SPK bundles Home Gallery, its Python runtime, and dependencies in a self-contained executable. DSM runs the service as the package user (`run-as: package`), without requiring a separately installed Python package. GitHub Actions builds and validates the package on pushes, pull requests, and version tags. Version tags such as `v1.2.3` attach both the native SPK and launcher SPK to the GitHub release.

The local build uses Docker to compile in a manylinux environment compatible with DSM's older glibc:

```bash
bash scripts/build_native_runtime.sh 1.2.3 x86_64
```

It writes `dist/homegallery-1.2.3-x86_64.spk`. A normal Linux-host PyInstaller build may require a newer glibc than DSM provides; use the script or the GitHub workflow.

## Per-user DSM and Photos access

The native package uses the current DSM user's authenticated session for Synology Photos and File Station API requests. Users sign in to DSM, then open Home Gallery from the DSM desktop shortcut. Home Gallery does not store a shared Photos username/password; DSM applies that user's own permissions. Before testing, enable **Synology Photos** and **File Station** for each intended DSM user under **Control Panel → User & Group → Applications**, and grant read/list access to the relevant folders. On first use, the slideshow defaults to that user's **Personal Photos** root (Synology Photos folder ID `0`), including its subdirectories. In `/settings`, the user can choose an accessible album or browse File Station shared folders. The File Station browser shows directories and browser-native AVIF, BMP, GIF, JPEG, PNG, and WebP files; choosing a File Station folder displays those original files recursively without Synology Photos thumbnail conversion. DSM permissions still control which folders can be listed and downloaded.

The installer detects DSM's configured HTTPS port and configures the Photos API at `https://<DSM hostname>:<DSM HTTPS port>/webapi`. API requests use HTTPS with certificate verification enabled, and the NAS must be able to resolve and reach that DSM hostname. The API hostname is kept identical to DSM's hostname so DSM receives the session cookie in the expected host context.

The **browser-facing Home Gallery URL must use the same hostname as the DSM URL used to sign in**. DSM session cookies are scoped to a hostname, not a port. A separate `gallery.example.net` hostname will not receive the DSM session issued for `nas.example.net`. The browser-facing DSM and Home Gallery pages should use HTTPS.

For example:

| Purpose | Example |
|---|---|
| DSM browser URL | `https://nas.example.net:5001` |
| Home Gallery browser URL | `https://nas.example.net:7443` |
| Internal Photos API URL | `https://nas.example.net:5001/webapi` |
| Local native listener | `127.0.0.1:3081` |

Configure a DSM reverse-proxy rule from the Home Gallery HTTPS address (same hostname, for example port `7443`) to `http://127.0.0.1:3081`. **Do not enter the DSM website URL if that URL currently opens DSM.** Use a separate HTTPS port such as `7443`, and configure that exact source port to forward to Home Gallery. Use the hostname and a trusted certificate already assigned to DSM, and preserve the incoming `Cookie` header so the package receives the DSM session. A separate HTTPS port allows side-by-side testing without changing the current Docker reverse proxy. Keep the native listener bound to `127.0.0.1`; port `3081` is NAS-local and is not the browser-facing URL.

Install and test alongside Docker:

1. Leave the current Docker deployment and reverse proxy unchanged.
2. In **Package Center → Manual Install**, select the native `.spk`.
3. Enter the Home Gallery reverse-proxy URL, including its HTTPS port, using the hostname you use to sign in to DSM (for example `https://nas.example.net:7443`). Do not enter the DSM site's address unless it is configured to proxy to Home Gallery. The package detects DSM's HTTPS API port. The wizard defaults the Home Gallery listener to `3081`, avoiding Docker's default `3080`.
4. The installer does **not** create the reverse proxy. In **Control Panel → Login Portal → Advanced → Reverse Proxy**, create a rule from HTTPS `nas.example.net:7443` to HTTP `127.0.0.1:3081`. Use your actual hostname and selected ports. Do not point the existing production Gallery hostname at the native service while testing.
5. Grant each intended DSM user permission to use Synology Photos and File Station, plus read/list access to the relevant folders, as described above.
6. Leave **Run after installation** checked so DSM starts the service and exposes its desktop shortcut.
7. Sign in to DSM as a user with Synology Photos and File Station enabled, open Home Gallery from DSM, and verify the slideshow starts from that user's Personal Photos. In settings, optionally choose an album or browse shared folders; verify the user can only list and display files allowed by their DSM permissions. Repeat with another DSM user who has different permissions.

On each request, Home Gallery uses the DSM session cookie supplied by the browser to authenticate its DSM HTTPS Photos API request. It keeps the session cookie and SynoToken only in server memory, evicting them about five minutes after inactivity (with a one-minute cleanup interval) or on process restart; neither is written to package configuration or logs. If a browser page request has no valid DSM session, Home Gallery stays on its own page and offers a DSM sign-in link to open in another tab, so returning to the Gallery is easy. If the Gallery still cannot see the session after sign-in, check that the reverse proxy forwards the browser's `Cookie` header and that DSM and Gallery use the same hostname. API requests continue to fail closed with `401` when the session is missing or invalid.

This is DSM-session authentication, not an OIDC username-to-service-account mapping. The Photos API receives the signed-in user's DSM session and enforces that user's album access. The optional OIDC flow described for Docker is separate.

## Data, upgrades, and rollback

The native service stores browser profiles and server caches separately from Docker, under the package's DSM package-variable directory. Profiles are isolated by DSM user and browser. Existing Docker profiles are not modified or migrated automatically; a new native install starts with its own profiles. Keep the Docker deployment until the native package has been validated.

Stopping or uninstalling the native package does not stop or remove the Docker deployment. Uninstalling the native SPK leaves its package data in place so it can be recovered or reused; remove that data manually only after confirming it is no longer needed. The DSM API endpoint and listener settings are reused during package upgrades.

## Current limits

- The native package is experimental until installed and exercised on supported NAS hardware.
- The first build is x86_64 only. DSM version alone does not make an x86_64 executable compatible with ARM hardware.
- DSM cookie forwarding, HTTPS API access, and Synology Photos token behavior must be confirmed on the target DSM/Photos version before relying on per-user access.
- The package adds a DSM desktop URL shortcut, not a native DSM app window. Its `allUsers` setting makes the shortcut visible to all DSM users; this URL entry does not provide a per-user Home Gallery permission toggle. Per-user photo access is enforced by Synology Photos using the signed-in DSM session.
- DSM's **Control Panel → Login Portal → Applications** list is separate from package desktop shortcuts. This third-party URL shortcut is not registered there. Configure the Gallery endpoint under **Login Portal → Advanced → Reverse Proxy** instead.
- To update the desktop shortcut URL on an existing installation, install the next package upgrade and enter the new reverse-proxy URL in its upgrade wizard. Leave it blank to keep the current URL. The upgrade preserves package data and profiles.
- Synology Photos and File Station APIs, including original-file downloads, should be tested on the target DSM version before relying on them. File Station browsing is limited to DSM shared folders, not an unrestricted filesystem-root browser; DSM permissions and File Station download restrictions apply.
