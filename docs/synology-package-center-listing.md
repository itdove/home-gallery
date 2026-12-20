# Synology Package Center Listing

This file is the source packet for the Home Gallery Package Center submission.
The first public package version is `0.1.0`, and its SPK has been rebuilt and
validated. The submission support email is `support@itdove.com`; confirm that
the mailbox is monitored before submitting. Do not submit a local `dist/` path
or a GitHub Actions artifact URL:
Package Center needs a stable, publicly downloadable SPK URL.

## Package identity

| Field | Value |
| --- | --- |
| Package name | Home Gallery |
| Package ID | `homegallery` |
| Version | `0.1.0` |
| Architecture | `x86_64` |
| Minimum DSM | DSM 7.0-40000 |
| Distribution | Free |
| Project URL | https://github.com/itdove/home-gallery |
| Support URL | https://github.com/itdove/home-gallery/discussions |
| Support email | `support@itdove.com` |
| Package download | https://github.com/itdove/home-gallery/releases/download/v0.1.0/homegallery-0.1.0-x86_64.spk |
| SHA-256 | `22814d4db232ac17ee739d47fe9c22b4d98451f732fe13ac3d2547f4f959e9e8` |

The support email must be a monitored mailbox. GitHub Discussions is a useful
public support channel, but it does not replace the support email requested in
Synology's Package Center submission application.

## Short description

Photo slideshow dashboard for Synology Photos with per-user DSM access,
weather, and optional news.

## Long description

Home Gallery turns a DSM NAS into a simple photo display for a tablet, TV
browser, or another screen. The native package runs as a self-contained DSM 7
service and uses the signed-in DSM user's Synology Photos and File Station
permissions. It does not store a shared Synology password.

The main screen rotates photos, supports shuffle and previous/next controls,
shows photo metadata on demand, and can display a seven-day weather forecast.
Users can select an accessible Synology Photos album or browse an accessible
File Station directory. Directory selections can include subdirectories and
support common browser image formats. Settings and the selected source are
stored separately for each browser profile.

The package listens only on `127.0.0.1` and is intended to be published with a
manual DSM Login Portal reverse-proxy rule. The reverse-proxy hostname must be
the same hostname used for DSM sign-in so the DSM session cookie reaches Home
Gallery. The package does not create or manage that proxy rule.

## Important compatibility note

This submission candidate supports DSM 7 on `x86_64` NAS models. ARM and other
architectures are not supported by this artifact. Synology Photos, File
Station permissions, reverse-proxy cookie forwarding, and Package Center
lifecycle behavior must be confirmed on each target DSM/Photos version before
claiming hardware qualification.

Do not change this package to `noarch`: the native SPK embeds an x86-64
PyInstaller executable and runtime. The separate desktop launcher package is
architecture-independent and may use `noarch`; this native service package
must remain `x86_64`.

## Screenshots

Submit the PNG files in `docs/assets/synology-package/` with the listing. They
use representative, privacy-safe imagery and show the product's primary
workflows:

1. `home-gallery-slideshow.png` - photo slideshow with navigation, weather,
   news, settings, and photo-information controls.
2. `home-gallery-weather.png` - seven-day forecast and weather details.
3. `home-gallery-settings.png` - slideshow source, city search, and display
   settings.
4. `home-gallery-package-settings.png` - administrator-only package URL and
   local port settings.

The screenshots contain no NAS hostname, account name, session cookie, private
photo, or secret. If Synology requests a different image count or dimension,
resize these captures without changing their content.

## Install and operation material

Attach or link these documents when the reviewer requests more detail:

- [Native SPK user manual](synology-native-user-manual.md)
- [Native SPK qualification matrix](synology-native-spk-qualification.md)
- [Submission release notes](synology-package-release-notes.md)
- [Project license](../LICENSE)

The manual includes the reverse-proxy setup, DSM permission prerequisites,
first-use flow, package settings, upgrade/rollback behavior, and the reviewer
test scenario.

## Reproducible build and validation

Run from the repository root using the project's native SPK build prerequisites:

```bash
python3 -m unittest discover -s tests -v
bandit -r app.py scripts tests -ll
python3 -m compileall -q app.py scripts tests
sh -n skp/home-gallery/scripts/port-check \
  skp/home-gallery/scripts/preinst \
  skp/home-gallery/scripts/postinst \
  skp/home-gallery/scripts/preuninst \
  skp/home-gallery/scripts/postuninst \
  skp/home-gallery/scripts/preupgrade \
  skp/home-gallery/scripts/postupgrade \
  skp/home-gallery/scripts/start-stop-status
bash -n scripts/test_native_lifecycle.sh
PUBLISH_VERSION=0.1.0
bash scripts/build_native_runtime.sh "$PUBLISH_VERSION" x86_64
bash scripts/test_native_lifecycle.sh "dist/homegallery-${PUBLISH_VERSION}-x86_64.spk"
sha256sum "dist/homegallery-${PUBLISH_VERSION}-x86_64.spk"
```

Record the exact command output, package checksum, build date, and test host in
the release record. The validated `0.1.0` checksum is
`22814d4db232ac17ee739d47fe9c22b4d98451f732fe13ac3d2547f4f959e9e8`. The
lifecycle simulation is strong host-side evidence, but it does not replace
installation on a real DSM NAS.

### Antivirus evidence

Synology's public publishing guide does not name a mandatory antivirus product.
If Synology requests scan evidence, use the current approved scanner available
to the maintainer and retain its version, virus-definition date, scan date,
SPK filename, checksum, and clean result.

For a reproducible host-side ClamAV scan, run:

```bash
clamscan --version
freshclam
clamscan --infected --recursive --archive-verbose \
  dist/homegallery-0.1.0-x86_64.spk
sha256sum dist/homegallery-0.1.0-x86_64.spk
```

As a DSM cross-check, install or update **Antivirus Essential** from Package
Center, update its virus definitions, copy the exact SPK into a temporary DSM
shared folder, run a custom/folder scan, and retain the clean-result report or
screenshot. The scan result must identify the same SPK checksum submitted for
review.

The exact published SPK was scanned with ClamAV 1.4.7 on 2026-12-20 from
12:44:50 to 12:45:00. The scan reported 1 file scanned, 0 infected files, and
3,628,218 known viruses. Its SHA-256 was
`22814d4db232ac17ee739d47fe9c22b4d98451f732fe13ac3d2547f4f959e9e8`.

## Submission checklist

### Prepared in this repository

- [x] Package description, project URL, and support URL.
- [x] Stable GitHub release URL pattern for the native SPK.
- [x] Screenshot set and screenshot privacy guidance.
- [x] Concise operation manual and reviewer test scenario.
- [x] Reproducible build, lifecycle, and checksum commands.
- [x] Release notes and known-limitations text.

### Owner-only before submission

- [x] Reset the release command to `0.1.0` and create the matching `v0.1.0` Git
  tag/release.
- [x] Build the release SPK and confirm the recorded `0.1.0` checksum above.
- [x] Confirm the SPK is publicly downloadable at the release URL.
- [x] `support@itdove.com` was tested from an independent mailbox, delivery and
  reply were confirmed, and the mailbox was verified on 2026-12-20.
- [x] Install the exact SPK on the declared DSM/hardware target and complete
  the qualification test pass; retain the detailed results in the
  qualification matrix.
- [x] Antivirus Essential custom scan completed on 2026-12-20 at 11:48:58:
  1 file scanned, 0 infected files, with virus definitions updated at
  11:46:35. Retain the DSM scan-log screenshot with the release evidence.
- [x] ClamAV 1.4.7 scan completed on 2026-12-20 from 12:44:50 to 12:45:00:
  1 file scanned, 0 infected files, 3,628,218 known viruses, matching the
  published SPK checksum above.
- [ ] Complete the [Synology developer application](https://www.synology.com/en-global/support/developer#apply)
  and accept the [Package Center Developer Distribution Agreement](https://www.synology.com/en-global/company/legal/Pkg_Center_Dev_Distri_Agreement)
  and [Package Center Terms](https://www.synology.com/en-global/company/legal/package_center).
- [ ] Submit the package, listing text, screenshots, release notes, manual,
  download URL, project URL, and support contact through Synology's developer
  portal.
- [ ] Record Synology reviewer questions and responses in the issue tracker.

## Submission tracker

| Item | Owner | Status | Evidence or next action |
| --- | --- | --- | --- |
| Listing copy | Maintainer | Ready | This document |
| Project URL | Maintainer | Ready | `https://github.com/itdove/home-gallery` |
| Support URL | Maintainer | Ready | GitHub Discussions |
| Support email | Maintainer | Verified | External delivery and reply confirmed on 2026-12-20 |
| Download URL | Maintainer | Ready | Published `v0.1.0` at the recorded GitHub release URL |
| Screenshot assets | Maintainer | Ready | `docs/assets/synology-package/` |
| User manual | Maintainer | Ready | `docs/synology-native-user-manual.md` |
| Release notes | Maintainer | Ready | `docs/synology-package-release-notes.md` |
| Host qualification | Maintainer | Verified | Maintainer reports installation and qualification testing complete |
| Antivirus scan | Maintainer | Verified | ClamAV 1.4.7: 1 file scanned, 0 infected; Antivirus Essential custom scan also recorded on 2026-12-20 |
| Developer application | Maintainer | Pending | Complete Synology application and agreements |
| Review submission | Maintainer | Pending | Submit after all owner-only fields are complete |

## Official Synology references

- [Submitting the Package for Approval](https://help.synology.com/developer-guide/publish_package/summit_package_for_approval.html)
- [Package Review](https://help.synology.com/developer-guide/appendix/publication_review.html)
- [Responding to User Issues](https://help.synology.com/developer-guide/publish_package/repond_to_user_issue.html)
