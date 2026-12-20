# Home Gallery Native SPK Release Notes

These are release notes for the GitHub SPK artifact. They are not a submission
to the official Synology Package Center; the active distribution target is
SynoCommunity.
The first public package version is `0.1.0`.

## 0.1.0 - 2026-12-20

Initial native DSM 7 release of Home Gallery for supported `x86_64` NAS models.
The package includes a self-contained runtime, per-user DSM-session access to
Synology Photos and File Station, slideshow and weather features,
administrator-only package settings, loopback-only service binding, DSM port
registration, and install, upgrade, rollback, and uninstall lifecycle hooks.

### Compatibility

- Minimum DSM: `7.0-40000`.
- Architecture: `x86_64`.
- Package filename: `homegallery-0.1.0-x86_64.spk`.
- SHA-256: `22814d4db232ac17ee739d47fe9c22b4d98451f732fe13ac3d2547f4f959e9e8`.

### Validation

The rebuilt `0.1.0` artifact passed SPK metadata validation and the native
lifecycle simulation. The repository's unit tests, Python compile checks, and
shell syntax checks and Bandit security scan also pass. The commands are in the
native user manual and qualification matrix.

ClamAV 1.4.7 scanned the exact published SPK on 2026-12-20 from 12:44:50 to
12:45:00. It scanned 1 file, found 0 infected files, and reported 3,628,218
known viruses. The scan matched the published checksum above.

Physical DSM installation, target-model compatibility, DSM reverse-proxy cookie
forwarding, Synology Photos/File Station behavior, and approved virus scans were
validated on the declared maintainer NAS. Repeat the target test for each
additional NAS model or DSM/Photos version before expanding support.

### Known limitations

- ARM and non-`x86_64` architectures are not supported by this artifact.
- A DSM administrator must create and maintain the same-host HTTPS
  reverse-proxy rule; the package does not create it automatically.
- Synology Photos and File Station are internal APIs and can vary by DSM and
  package version.
- Qualification evidence applies to the declared maintainer NAS; additional NAS
  models require their own Package Center, identity, proxy, and Log Center tests.
