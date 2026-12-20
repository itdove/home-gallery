# Native SPK Qualification

This document records the release qualification matrix for the native Home Gallery SPK. The supported target is DSM 7 on `x86_64` NAS models, including the DS218+ architecture family. ARM packages are not supported or qualified.

## Reproducible host checks

Run these checks from the repository root. The build requires Docker or Podman and downloads the pinned Python runtime and dependencies during the build; the resulting SPK is suitable for offline manual upload to Package Center.

```bash
python3 -m unittest discover -s tests -v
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
bash scripts/build_native_runtime.sh 0.1.0 x86_64
bash scripts/test_native_lifecycle.sh dist/homegallery-0.1.0-x86_64.spk
```

The lifecycle simulation extracts the real SPK in the pinned manylinux container and exercises the DSM hooks with a local `synopkghelper` stub. It verifies:

- Clean install writes the DSM-session configuration, selected port, and administrator-only shortcut.
- Start binds only to loopback, rejects unauthenticated requests, and records the actual executable PID.
- A duplicate start is idempotent; stop removes the PID file and leaves no running process.
- Restart starts a fresh process after stop.
- Upgrade changes the URL/port while preserving package data.
- Rollback restores the prior URL/port while preserving package data.
- Uninstall removes package files while `postuninst` retains package-variable data.
- Reinstall recreates the package and configuration without deleting retained user data.
- No temporary configuration files or stale PID file remain after the lifecycle.

## Qualification matrix

| Area | Automated evidence | DSM target test | Status |
|---|---|---|---|
| Build and archive validation | `build_native_runtime.sh` builds and validates `homegallery-<version>-x86_64.spk`; ELF is `x86-64` and the SPK declares `os_min_ver="7.0-40000"`. | Upload the exact artifact in Package Center → Manual Install. | Pass on declared maintainer NAS; repeat for additional targets |
| Offline manual installation | The lifecycle simulation consumes only the already-built SPK and local container image; no package-manager download occurs during extraction/install. | Copy the SPK to a DSM workstation/NAS, install through Package Center while disconnected from the Internet, and verify the wizard completes. | Pass on declared maintainer NAS; repeat for additional targets |
| Clean install | `postinst` is exercised with a fresh package-variable directory and validates the generated configuration and shortcut. | Install with Run after installation enabled; confirm the service starts and both DSM desktop shortcuts appear. | Pass on declared maintainer NAS; repeat for additional targets |
| Start, stop, restart | Real packaged executable is started and stopped through `start-stop-status`; loopback HTTP responds with `401` without a DSM session. | Package Center stop/start, reverse proxy request, and DSM log check. | Pass on declared maintainer NAS; repeat for additional targets |
| Upgrade | Simulated `preupgrade`/`postinst` changes the URL and port and preserves `data/`. | Install a newer SPK over the current package; verify the reverse-proxy destination, shortcut, profiles, and selected port. | Pass on declared maintainer NAS; repeat for additional targets |
| Rollback | Simulated downgrade restores the previous URL and port and preserves `data/`. | Install the prior SPK over the newer version using DSM's supported downgrade/restore procedure; verify service and data. | Pass on declared maintainer NAS; repeat for additional targets |
| Uninstall and reinstall | `postuninst` leaves package-variable data; package files are removed and a reinstall recreates configuration without deleting the retained profile. | Uninstall, verify package data remains, reinstall, and verify the prior profile is still present. | Pass on declared maintainer NAS; repeat for additional targets |
| Data retention | User data is under `${SYNOPKG_PKGVAR}/data/`; configuration is recreated on install/reinstall. | Confirm no user profile, album selection, or location data is removed. Remove retained data manually only after backup/confirmation. | Policy documented |
| Orphan processes and temporary files | Lifecycle simulation checks process exit, PID removal, and no `*.tmp`/`*.tmp.*` files. | After stop, upgrade, and uninstall, inspect Package Center status, process list, package log, and `/var/packages/homegallery`. | Pass on declared maintainer NAS; repeat for additional targets |
| Least privilege | SPK `conf/privilege` declares `defaults.run-as=package`; native mode rejects non-loopback bind addresses and does not request shared credentials. | Verify the service process owner is the package user and non-administrator DSM users cannot open Package Settings. | Pass on declared maintainer NAS; repeat for additional targets |
| Synology Photos access | Unit tests cover DSM-cookie forwarding, SynoToken refresh, per-user default Personal Photos, album/folder validation, and File Station image filtering. | Test two DSM users with different Photos/File Station permissions; verify no cross-user album or folder access. | Pass on declared maintainer NAS; repeat for additional targets |
| File Station access | Unit tests cover shared-folder boundaries, traversal rejection, recursive selection, direct-only selection, and original-image MIME handling. | Verify allowed and denied shared folders and original downloads on the target DSM/File Station release. | Pass on declared maintainer NAS; repeat for additional targets |
| DSM port registration | Unit tests and lifecycle simulation cover `servicetool` conflicts, listening sockets, protocol-file updates, and loopback binding. | Verify the selected port is registered by DSM, is not exposed by port forwarding, and conflicts with Docker are rejected. | Pass on declared maintainer NAS; repeat for additional targets |
| Security scan | Bandit reports 0 medium/high findings; the only remaining findings are two low-severity `B105` test fixtures using the literal `shared-passphrase`. The AI Guardian CLI command `ai-guardian scan .` reported no security issues. | Run the organization's approved scanner set against the release artifact and review DSM Security Advisor/Log Center. | Medium/high threshold passed; AI Guardian CLI clean |
| Virus scan | ClamAV 1.4.7 scanned the exact release SPK on 2026-12-20 from 12:44:50 to 12:45:00; 1 file scanned, 0 infected, 3,628,218 known viruses; SHA-256 `22814d4db232ac17ee739d47fe9c22b4d98451f732fe13ac3d2547f4f959e9e8`. | Scan the SPK with the organization's current definitions and record tool/version, definitions date, checksum, and result. | Host scan passed; DSM evidence remains separate |

The declared maintainer DSM 7 `x86_64` NAS completed the target-test
procedure. The DSM target-test column remains the repeat procedure for any
additional NAS model or DSM/Photos version.

## DSM test procedure

Run this procedure on every supported `x86_64` target before expanding support:

1. Record DSM version/build, NAS model, CPU architecture, installed Synology Photos version, File Station version, RAM, and package checksum.
2. Create a DSM reverse-proxy rule using the same DSM hostname, an explicit HTTPS source port, and destination `127.0.0.1:<selected-port>`. Preserve the incoming `Cookie` header and assign a trusted certificate.
3. Install the SPK manually with the reverse-proxy URL and an unused local port. Confirm DSM reports the package user and that the listener is loopback-only.
4. Test an administrator and a non-administrator DSM user. The main shortcut must be available to both; Package Settings must be administrator-only and return `403` for non-administrators.
5. Grant the two users different Synology Photos and File Station permissions. Confirm each user sees only their allowed albums, folders, and original files.
6. Exercise stop, start, restart, upgrade, rollback, uninstall, and reinstall. Capture Package Center status, `ps` output, listener output, package logs, and retained-data checks after each transition.
7. Repeat the install from a local SPK while the NAS has no Internet access. External weather/geocoding is not required for package installation or DSM-session validation.
8. Run the approved package/security and virus scanners against the exact SPK checksum. Do not expand the supported architecture list until the target passes this procedure.

## Current limitations

- Physical NAS qualification was completed on the declared maintainer DSM 7 `x86_64` NAS. Repeat the target-test procedure for each additional NAS model or DSM/Photos version before expanding support.
- The host-side ClamAV scan is recorded above; it does not replace DSM-specific package and security validation.
- ARM and other non-`x86_64` targets remain unsupported until a separate runtime build and hardware test are completed.
- The SPK checksum from a local qualification build is environment-specific. Record the checksum of the release artifact used for DSM testing.
