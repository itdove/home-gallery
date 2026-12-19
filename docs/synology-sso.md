# Synology SSO (OIDC) for Home Gallery

This guide configures Synology SSO Server as Home Gallery's OpenID Connect (OIDC) provider. It uses example hostnames and addresses; replace them with your own values. Do not publish your OIDC application secret.

## How the URLs fit together

Use separate HTTPS hostnames for the identity provider (the NAS) and Home Gallery:

| Purpose | Example |
|---|---|
| Synology SSO/DSM URL | `https://nas.example.net:5001` |
| Home Gallery URL | `https://gallery.example.net` |
| OIDC callback registered in SSO Server | `https://gallery.example.net/auth/callback` |
| Example OIDC Well-known URL | `https://nas.example.net:5001/webman/sso/.well-known/openid-configuration` |

The NAS URL is the identity provider. The Gallery URL is the OIDC client. Do not use the Gallery hostname with DSM's port `5001`; that port serves DSM, not the Gallery reverse proxy. Home Gallery should be reached at the reverse-proxied HTTPS URL, normally on port `443`.

Both DNS names must resolve from the browser and from the Home Gallery container. You can create the records with Synology DNS Server, AdGuard, your router's/local DNS service, or an external DNS provider. For a LAN-only setup, use local or split-horizon DNS to resolve the names to the NAS's LAN address; a public DNS record can instead resolve to a public address if remote access is intended and the required network routing is configured. Do not expose the NAS or Gallery ports to the internet unless that is an intentional, secured deployment choice. DNS resolution alone does not create a reverse-proxy route or issue a certificate.

## 1. Install and configure SSO Server

1. Install **SSO Server** from Package Center and open it.
2. Under **General Settings**, choose **Domain/LDAP/Local** if local DSM accounts will sign in. LDAP is not required for local users. Enable **Allow login with SSO for local users** if the option is shown.
3. Set the server URL to the NAS's HTTPS hostname. For the example above, use `https://nas.example.net:5001`.
4. Use **HTTPS**. If using DSM's usual HTTPS port `5001`, leave **Enable default ports** unchecked. If you instead enable the default HTTPS port, use the corresponding port-443 URL consistently.
5. The alias, custom port, and custom-domain options under **Login Settings** are optional. Leave them unchanged for this initial setup unless you intentionally configure a separate SSO portal URL.

The SSO server URL must be a DNS hostname with a trusted TLS certificate; it cannot be an IP address or QuickConnect URL. See Synology's [SSO Server General Settings](https://kb.synology.com/en-global/DSM/help/SSOServer/sso_server_general_setting?version=7).

## 2. Assign and verify certificates

In **Control Panel → Security → Certificate → Settings → Configure**:

- The SSO endpoint on `nas.example.net:5001` uses the certificate assigned to **DSM**, or **System default** if DSM is not listed separately. SSO Server may not have its own row in this list.
- After creating the Gallery reverse-proxy rule in the next section, assign a certificate covering `gallery.example.net` to that reverse-proxy entry.

A wildcard certificate such as `*.gallery.example.net` covers `nas.example.net` and `gallery.example.net`, but not `sso.nas.example.net` (a wildcard covers one subdomain level). Check the certificate actually presented by each HTTPS URL; if the browser warns, stop and fix the certificate assignment rather than bypassing the warning.

Synology's [certificate guide](https://kb.synology.com/en-global/DSM/help/DSM/AdminCenter/connection_certificate) describes the certificate mapping. **System default** is used for services without a separate mapping.

## 3. Enable OIDC

1. Open **SSO Server → Service**.
2. Enable **OIDC** and save.
3. Synology may warn that SAML and the separate Synology SSO protocol will be disabled. Home Gallery uses OIDC only. Continue only if no existing applications depend on those other protocols.
4. Copy the **Well-known URL** displayed for OIDC. Open it from a LAN browser and confirm it returns JSON without a certificate warning. The discovery document should advertise PKCE `S256` and ID-token signing algorithm `RS256`, which Home Gallery requires.

The Well-known URL may not be available until OIDC is enabled. See Synology's [SSO Server Service guide](https://kb.synology.com/en-global/DSM/help/SSOServer/sso_server_service?version=7).

## 4. Route Home Gallery through HTTPS

Ensure `gallery.example.net` resolves to the NAS from the browser and container, using whichever DNS service is appropriate for the deployment. Then, in **Control Panel → Login Portal → Advanced → Reverse Proxy**, create a rule:

| Setting | Value |
|---|---|
| Source protocol | HTTPS |
| Source hostname | `gallery.example.net` |
| Source port | `443` |
| Destination protocol | HTTP |
| Destination hostname | `127.0.0.1` |
| Destination port | Home Gallery's published host port, `3080` by default |

When the reverse proxy and container are on the same NAS, bind the container port to loopback in `.env`:

```dotenv
HOME_GALLERY_BIND_ADDRESS=127.0.0.1
HOME_GALLERY_PORT=3080
```

Use the actual host port if it differs from `3080`. Recreate the container after changing the bind address. This prevents clients from bypassing HTTPS by connecting directly to the container's HTTP port. Do not forward the Gallery port through the router for a LAN-only deployment.

Assign the certificate covering `gallery.example.net` to the new reverse-proxy entry. Test `https://gallery.example.net` in a browser and confirm it reaches Home Gallery without a certificate warning. Do not append `:5001` to the Gallery URL.

## 5. Register Home Gallery as an OIDC application

After OIDC is enabled, open **SSO Server → Application → Add → OIDC**:

- **Application name:** `Home Gallery`
- **Redirect URI:** `https://gallery.example.net/auth/callback`

Use the exact HTTPS Gallery URL and callback path, with no extra slash or port. Save the application and copy its **Application ID** and **Application secret**. Keep the secret private; it belongs only in the server's `.env`.

## 6. Configure Home Gallery

Add these values to the Home Gallery `.env`, replacing the example values with the ones from your SSO Server:

```dotenv
AUTH_MODE=oidc
OIDC_DISCOVERY_URL=https://nas.example.net:5001/webman/sso/.well-known/openid-configuration
OIDC_CLIENT_ID=<application-id>
OIDC_CLIENT_SECRET=<application-secret>
OIDC_REDIRECT_URI=https://gallery.example.net/auth/callback
OIDC_SCOPES=openid
```

Prefer the exact Well-known URL copied from **SSO Server → Service → OIDC**, especially if the NAS uses a different hostname, port, or path. Protect the file (`chmod 600 .env`) and recreate the container so the new environment is loaded. For a source-based deployment:

```bash
docker compose up -d --build
```

The NAS deployment must use the OIDC-capable Home Gallery code and include the `PyJWT[crypto]` dependency. Merely adding `AUTH_MODE` to an older image does not add OIDC support. If required OIDC settings are missing or invalid, Home Gallery fails closed.

## 7. Limit which DSM users can use Home Gallery (optional)

SSO Server authenticates eligible DSM accounts, but its OIDC application registration does not provide a per-application user allowlist. Home Gallery can enforce its own exact, case-sensitive allowlist:

```dotenv
OIDC_ALLOWED_USERS=gallery-viewer
```

Use the exact DSM username or OIDC subject ID. Multiple values are comma-separated:

```dotenv
OIDC_ALLOWED_USERS=gallery-viewer,family-viewer
```

If unset, any account allowed to sign in to the configured SSO service can access Home Gallery. The allowlist restricts Home Gallery only; it does not prevent other users from signing in to DSM or SSO. Recreate the container after changing it.

The authenticated viewer does not need Synology Photos access in this Docker deployment. Home Gallery continues to fetch photos through its separate, server-side Synology Photos service account, so all allowed viewers see the album configured for that account. The native Synology SPK uses the signed-in DSM user's own Photos session for per-user album permissions; it has a same-host requirement and is documented separately.

## 8. Test sign-in

1. Open `https://gallery.example.net` in a private/incognito browser window.
2. Select **Continue with Synology** and sign in with an allowed local DSM account.
3. Confirm the browser returns to Home Gallery and the slideshow loads.

Signing out of Home Gallery clears its local session and attempts to end the Synology SSO session using Synology's JavaScript SDK. This is separate from standard OIDC logout and may not complete with every DSM/OIDC configuration. The sign-out page reports whether it received confirmation and always provides a **Sign in again** button; if logout is unconfirmed, that next sign-in may reuse the active DSM session. Home Gallery also requests `prompt=login` on new OIDC sign-ins, but Synology SSO may reuse its active session anyway. On a shared device, users should also sign out of DSM/SSO or clear site data for the DSM hostname. Closing all private windows clears that private session.

Do not bypass certificate warnings. If sign-in fails, first verify the exact redirect URI, the Well-known URL, certificate trust, and that both hostnames resolve from the browser and container.
