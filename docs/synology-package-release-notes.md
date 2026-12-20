# Home Gallery Native SPK Release Notes

These notes are the release-note source for the Package Center submission.
The first public package version is `0.1.0`. The host validation also exercised
an earlier `1.5.6` test artifact; the release values below are from the rebuilt
`0.1.0` SPK. Do not claim hardware or antivirus validation until the owner
records those results.

## 0.1.0 - 2026-12-20

### Added

- Native DSM 7 package for supported `x86_64` NAS models.
- Self-contained executable and Python runtime; no separate Python install is
  required on DSM.
- Per-user DSM-session access to Synology Photos and File Station.
- Personal Photos default source, accessible album selection, and File Station
  directory browsing with optional recursive discovery.
- Photo slideshow with shuffle, previous/next navigation, idle control hiding,
  and on-demand photo metadata.
- Built-in seven-day weather view with optional city search, fixed coordinates,
  and configurable news/weather links.
- Administrator-only package settings page for the reverse-proxy URL and local
  listener port.
- DSM port registration, loopback-only binding, package-user execution, and
  lifecycle hooks for install, upgrade, rollback, stop, start, and uninstall.

### Changed

- Native package configuration is isolated from other browser profiles.
- The application defaults to a loopback listener unless an explicit bind
  address is configured.
- Slideshow selection uses an OS-backed random source instead of a predictable
  pseudo-random generator.
- Shared-with-me albums request and retain their Synology Photos passphrase so
  non-administrator accounts can list the shared photos.
- Missing or expired DSM sessions redirect directly to the configured DSM
  sign-in page instead of displaying an intermediate error page.
- DSM sign-in redirects request the native Home Gallery launch target, and the
  settings album picker works when only one album is visible.
- The slideshow actions are arranged in a right-side 2x2 grid with News,
  Weather, Settings, and DSM/OIDC sign-out controls.
- The same action grid is available on the Weather and Settings pages for
  consistent navigation.
- Navigation uses the action grid exclusively; redundant close/back X controls
  were removed.
- Package upgrades retain package-variable data and reuse the configured URL
  and port when wizard fields are left blank.
- DSM session and Synology API failures fail closed without writing credentials,
  session cookies, or SynoTokens to package configuration or logs.

### Compatibility

- Minimum DSM: `7.0-40000`.
- Architecture: `x86_64`.
- Package filename: `homegallery-0.1.0-x86_64.spk`.
- SHA-256: `56d7e5af7fc70314e4c860222402fb0cd782aabd687a101f85c1eaaf1dbdcf55`.

### Validation

The rebuilt `0.1.0` artifact passed SPK metadata validation and the native
lifecycle simulation. The repository's unit tests, Python compile checks, and
shell syntax checks and Bandit security scan also pass. The commands are in the [Package Center listing
packet](synology-package-center-listing.md) and qualification matrix.

Physical DSM installation, target-model compatibility, DSM reverse-proxy
cookie forwarding, Synology Photos/File Station behavior, and approved virus
scans are release gates. Record each result before submission; host simulation
alone is not evidence that those gates passed.

### Known limitations

- ARM and non-`x86_64` architectures are not supported by this artifact.
- A DSM administrator must create and maintain the same-host HTTPS
  reverse-proxy rule; the package does not create it automatically.
- Synology Photos and File Station are internal APIs and can vary by DSM and
  package version.
- The qualification host cannot replace a physical NAS test for Package
  Center, package-user identity, certificate assignment, proxy cookie
  forwarding, or Log Center behavior.
