# SynoCommunity Target

Home Gallery is targeting the community-maintained [SynoCommunity](https://synocommunity.com/)
package repository rather than the official Synology Package Center
certification program.

## Current State

This repository contains the application, a custom native x86_64 SPK builder,
Docker publishing, lifecycle tests, and release documentation. The existing
`skp/home-gallery` tree is a custom SPK source tree. It is not an `spksrc`
package and cannot be submitted to SynoCommunity as-is.

The existing GitHub release and GHCR workflows remain useful for application
source and test artifacts. They are not SynoCommunity publishing workflows.

## Required Migration

Create a package recipe in a fork or branch of
[`SynoCommunity/spksrc`](https://github.com/SynoCommunity/spksrc) with the
standard package shape:

```text
spk/homegallery/Makefile
spk/homegallery/src/
spk/homegallery/src/service-setup.sh
spk/homegallery/src/wizard_templates/    # if the wizard is retained
spk/homegallery/src/conf/                # DSM 7 resource and privilege files
spk/homegallery/CHANGELOG
spk/homegallery/LICENSE
```

The recipe must use `spksrc.spk.mk`, declare package metadata and service
behavior through Makefile variables, and list the files through the framework's
staging/PLIST mechanisms. The current custom `scripts/build_native_spk.py`
cannot replace that recipe.

## Open Gaps

- **Recipe:** No `spk/homegallery/Makefile`, `PLIST`, `CHANGELOG`, or `src/`
  recipe exists in this repository.
- **Runtime build:** The current native runtime is a PyInstaller x86_64 build
  produced in a manylinux container. A SynoCommunity recipe must select a
  supported cross-build/runtime strategy instead of assuming the existing
  x86_64 binary.
- **Architecture:** The current SPK supports only `x86_64`. Decide whether the
  first community PR targets `x64` only or adds `aarch64` and `armv7` builds.
- **DSM floor:** The current custom metadata says DSM `7.0-40000`. Set the
  SynoCommunity `REQUIRED_MIN_DSM` from the tested package/runtime combination;
  do not copy the custom value without validating it against the recipe.
- **Dependencies:** Document and package every runtime dependency through
  `DEPENDS`, `BUILD_DEPENDS`, or `SPK_DEPENDS`, and review licenses for bundled
  Python/runtime components.
- **CI:** SynoCommunity's own PR CI must build the package matrix. The current
  GitHub release workflow only builds the custom SPK and attaches it to a
  GitHub release.
- **Publishing:** After review and merge, SynoCommunity maintainers handle
  package publishing and activation. There is no official Synology developer
  application or Developer Distribution Agreement step in this route.

## Metadata Mapping

The first recipe should preserve these product decisions, subject to
SynoCommunity review:

| Current behavior | `spksrc` mapping |
| --- | --- |
| Package ID `homegallery` | `SPK_NAME = homegallery` |
| Display name Home Gallery | `DISPLAY_NAME = Home Gallery` |
| Apache License 2.0 | `LICENSE = Apache-2.0` and include the license file |
| Package-user service | `SERVICE_USER = auto` |
| Managed daemon | `SERVICE_SETUP = src/service-setup.sh`, `STARTABLE = yes` |
| Native HTTP service | `SERVICE_PORT` and `SERVICE_PORT_TITLE` |
| DSM install/upgrade settings | `WIZARDS_DIR` and wizard templates |
| DSM 7 resource/privilege files | `src/conf` plus the framework resource rules |

## PR Plan

1. Fork or branch `SynoCommunity/spksrc` and add the recipe as a draft PR.
2. Build at least one supported architecture with the SynoCommunity toolchain.
3. Run the package on the declared maintainer NAS and record model, DSM
   version, architecture, install/upgrade/uninstall, service, permissions, and
   Photos/File Station results.
4. Include a focused PR description, changelog, license information, tested
   architectures, and any unsupported architecture declarations.
5. Address CI and maintainer review before marking the PR ready.
6. Test the activated package from the SynoCommunity repository before public
   version activation.

## Distribution Notes

The GitHub `v0.1.0` release remains an independent artifact and does not make
Home Gallery a SynoCommunity package. Do not describe it as SynoCommunity
published until a recipe has been reviewed, merged, built, and activated by
that project.

The security disclaimer, Apache license, support contact, backup guidance, and
non-affiliation statement remain appropriate for either distribution route.
