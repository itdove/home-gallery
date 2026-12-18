# Synology DSM launcher package

The optional Home Gallery Launcher is a small, architecture-independent (`noarch`) DSM package. It declares `run-as: package` and adds a **Home Gallery** shortcut to the DSM desktop menu, opening an already-running Home Gallery service. It does not install, start, update, or manage the Home Gallery container.

## Build and download

GitHub Actions builds and validates the `.spk` on pushes, pull requests, and version tags. Build artifacts are available on the corresponding Actions run. When a version tag such as `v1.2.3` is pushed, the workflow also attaches `gallery.example.net` to the GitHub release.

The package is generic: it does not contain a deployment's private hostname. During manual installation, DSM asks for the Home Gallery HTTPS URL.

## Install

1. Deploy Home Gallery separately, configure its HTTPS reverse proxy, and verify that the Gallery URL works without a certificate warning.
2. Download the launcher `.spk` from a GitHub Actions artifact or release.
3. In DSM, open **Package Center → Manual Install** and select the `.spk`.
4. In the install wizard, enter the Gallery HTTPS URL, for example `https://gallery.example.net Include a non-default port or path only if the working Gallery URL requires it.
5. Leave **Run after installation** checked for the shortcut to appear immediately. If unchecked, the package is installed but stopped, so DSM does not expose its menu shortcut until you start the launcher from Package Center. This controls only the launcher; it does not start or stop the Home Gallery container.
6. Complete installation. The Home Gallery shortcut should appear in the DSM desktop menu and open the configured URL.

DSM may show its normal warning for a third-party package. Review the package source before installing it.

## Change the URL or remove the shortcut

The URL is selected in the install wizard and retained across package upgrades. To change it, uninstall the launcher and install it again with the new URL. Uninstalling the launcher does not remove or stop the Home Gallery container or its data.

This package adds a DSM desktop-menu shortcut. It is not a native DSM application and does not add an entry to **Control Panel → Login Portal → Applications**.

## Build locally

Python 3 and its standard library are sufficient:

```bash
python3 scripts/build_launcher.py --version 1.2.3 --output dist
```

The builder creates and validates a noarch `.spk` in `dist/`.
