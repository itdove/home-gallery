# Home Gallery Native SPK User Manual

This manual is written for a DSM reviewer or an administrator installing the
native Home Gallery package. It covers the `homegallery-0.1.0-x86_64.spk`
submission artifact.

## Requirements

- DSM 7.0-40000 or newer on a supported `x86_64` NAS.
- Synology Photos and File Station enabled for each DSM user who will browse
  photos.
- Read/list access to the albums or shared folders that each user should see.
- A DSM Login Portal reverse-proxy rule using the same hostname as DSM, an
  explicit HTTPS source port, a trusted certificate, and destination
  `127.0.0.1:<local-port>`.
- The reverse proxy must preserve the incoming `Cookie` header.

ARM and other non-`x86_64` targets are not supported by this SPK. Do not use a
different hostname for the Home Gallery proxy: DSM's session cookie is scoped
to the DSM hostname.

## Install

1. Create the reverse-proxy rule before opening Home Gallery. In DSM, open
   **Control Panel -> Login Portal -> Advanced -> Reverse Proxy** and create an
   HTTPS source with the DSM FQDN and an unused port, such as
   `https://nas.example.net:7443`. Route it to HTTP `127.0.0.1:3081` and `/`.
2. In **Control Panel -> Security -> Certificate -> Settings**, assign a
   trusted certificate covering the DSM FQDN used by the proxy.
3. Open **Package Center -> Manual Install**, select the native SPK, and accept
   DSM's third-party package warning after reviewing the source.
4. In the package wizard, enter the exact browser-facing reverse-proxy URL,
   including its HTTPS port. Use the default local listener port `3081` unless
   it conflicts with DSM or another local service. Keep the bind address at
   `127.0.0.1`.
5. Leave **Run after installation** enabled. DSM installs the service as the
   package user, creates the Home Gallery desktop shortcut, and creates the
   administrator-only **Home Gallery Package Settings** shortcut.
6. If the package is not running, start it from Package Center. Update the
   reverse-proxy destination if a different local port was selected.

The installer does not create the reverse-proxy rule, expose a public listener,
or request a shared Synology username and password. It discovers DSM's HTTPS
port and uses the browser's DSM session for Photos and File Station requests.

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

## First use

1. Sign in to DSM as an intended user.
2. Open the **Home Gallery** desktop shortcut or the configured HTTPS proxy
   URL.
3. Confirm that the first slideshow starts from that user's Personal Photos.
4. Use the gear button to open **Home Gallery settings**.
5. Select an accessible Synology Photos album, or select **Directory** and
   browse an accessible File Station shared folder.
6. For a directory source, leave **Include subdirectories** enabled to include
   supported images below the selected folder. Disable it to use only images
   directly inside that folder.
7. Configure a city or latitude/longitude for weather. If no city or fixed
   coordinates are selected, the browser's saved location is used when
   available.
8. Return to the gallery. The slideshow rotates photos at the configured
   interval, supports shuffle and previous/next controls, and hides controls
   after the idle timeout. Touching or interacting with the screen shows them
   again.

## Gallery controls

- **Gear**: open per-browser slideshow and weather settings.
- **Weather**: show the built-in seven-day forecast, then return to photos
  after the configured timeout. A custom weather URL can open in a new tab.
- **Newspaper**: open the configured news URL in a new tab, when enabled.
- **Previous/Next**: move through the selected photo source.
- **Information**: show capture time, location/address, resolution,
  description, and available EXIF metadata.
- **Back to photos**: leave the weather view immediately.

Settings, the selected source, and the browser location are isolated per
browser profile. The **Reset this device to defaults** action affects only the
current profile.

## Administrator package settings

The **Home Gallery Package Settings** desktop shortcut is administrator-only.
The page changes the package-wide HTTPS launch URL and local listener port; it
does not change user profiles or photo selections.

1. Open **Home Gallery Package Settings** as a DSM administrator.
2. Enter the exact HTTPS reverse-proxy URL and an available port from `1024`
   through `65535`.
3. Save the settings.
4. If the port changed, change the DSM reverse-proxy destination to
   `127.0.0.1:<new-port>`.
5. Stop and start Home Gallery from Package Center.

The service always binds to `127.0.0.1`. The settings page and server both
reject non-administrator access with `403`.

## Upgrade, rollback, and removal

- **Upgrade**: install the newer SPK over the existing package. Leave wizard
  fields blank to retain the existing launch URL or local port. Package data,
  browser profiles, and selections remain under DSM's package-variable
  directory.
- **Rollback**: use DSM's supported downgrade or restore procedure with the
  prior SPK. Confirm that the previous URL and port work and that package data
  remains present.
- **Stop/start**: use Package Center. Stop removes the service PID and does
  not affect profile data.
- **Uninstall**: package files and the running service are removed, but the
  package-variable data is intentionally retained for recovery or reinstall.
  Remove retained data manually only after backup and confirmation.

## Reviewer test scenario

Use two DSM accounts with intentionally different Photos/File Station
permissions. Record the DSM build, NAS model, architecture, Photos version,
File Station version, SPK filename, and SHA-256 before testing.

| Step | Action | Expected result |
| --- | --- | --- |
| 1 | Install the SPK offline through Package Center | The wizard completes without downloading dependencies; the package runs as the package user |
| 2 | Start the package and open the reverse-proxy URL without a DSM session | Home Gallery rejects the request with `401`; no unauthenticated photo data is shown |
| 3 | Sign in as user A and open Home Gallery | User A sees only permitted Photos albums and starts from Personal Photos by default |
| 4 | Choose a permitted File Station folder | Directories and browser-supported images are listed; traversal outside shared-folder boundaries is rejected |
| 5 | Sign in as user B with different permissions | User B cannot see user A's albums, folders, or browser profile selections |
| 6 | Change slideshow and weather settings | The current browser profile saves the changes; another browser profile remains independent |
| 7 | Open Package Settings as an administrator | URL and port can be changed; the page requests a restart when needed |
| 8 | Open Package Settings as a non-administrator | The shortcut is hidden and direct access returns `403` |
| 9 | Stop and start the package | The service stops cleanly, restarts with a fresh PID, and remains loopback-only |
| 10 | Upgrade and then roll back | URL/port changes follow the selected package version and package data remains |
| 11 | Uninstall and reinstall | Package files and process are removed; retained package-variable data is preserved and reused |
| 12 | Inspect DSM logs and process/listener state | No stale PID, temporary configuration, orphan process, or unexpected public listener remains |

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Browser cannot open Home Gallery | Confirm the package is running, the proxy destination points to the selected local port, and the proxy source uses the DSM hostname |
| Sign-in is rejected | Confirm the browser is signed in to DSM at the same hostname used by the Home Gallery proxy and that the `Cookie` header is forwarded |
| Certificate warning | Assign a trusted certificate covering the proxy hostname; do not bypass TLS warnings |
| No albums or folders appear | Enable Synology Photos and File Station for the DSM account and grant read/list permission to the intended sources |
| Port conflict during install | Choose an unused port and update the reverse-proxy destination; DSM registrations and listening local services are both checked |
| Package settings returns `403` | The page is intentionally restricted to DSM administrators |
| Photos work but weather is empty | Configure a city or coordinates and allow outbound access to the configured weather/geocoding services |

## Scope and limitations

- The package is experimental until it has passed the physical DSM procedure on
  each declared target.
- The artifact is `x86_64` only.
- Synology Photos and File Station APIs are internal APIs and may differ across
  DSM/Photos releases.
- The service never binds beyond loopback and requires a manually maintained
  same-host HTTPS reverse proxy.
- Photo responses are not cached by compliant browsers, but screenshots and
  deliberate downloads cannot be prevented.
