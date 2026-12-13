# Integrations (0.7.0)

JARVIS can work with services you use: Gmail, Google Calendar, Google Drive, Outlook (mail and calendar),
Microsoft Teams, OneDrive, GitHub, n8n, any REST API, webhooks (outgoing and incoming), SAP OData services,
Power Automate flows and Dataverse.

## Verification status

**None of these connectors has been tested with a real account yet.** Each one was tested against a local
imitation of the service's API (`tests/fake_services.py`), built from the service's public documentation for the
requests JARVIS makes. That proves that JARVIS sends the requests it is meant to send and handles the answers and
errors. It does not prove that the real service accepts them (scopes, consent screens, API changes, tenant
policies).

| Connector | Implemented | Tested against an imitation | Live-verified | Notes |
|---|---|---|---|---|
| Gmail (search, read, draft, send) | yes | yes | **no** | Google OAuth desktop client needed |
| Google Calendar (list, create, delete) | yes | yes | **no** | invitations are sent only if attendees are given (and shown first) |
| Google Drive (search, read text/export Docs, create text file) | yes | yes | **no** | never replaces an existing file |
| Outlook mail + calendar (Graph) | yes | yes | **no** | Entra ID app (public client, PKCE) |
| Teams (chats, channels, post) | yes | yes | **no** | needs a work/school account; personal accounts have little Teams API access |
| OneDrive (search, read text, create text file) | yes | yes | **no** | `conflictBehavior=fail`: never overwrites |
| GitHub (repo, issues, PRs, files, create issue, comment) | yes | yes | **no** | a live check of public reads was attempted from the build machine and was refused by that machine's network proxy - not by GitHub; run `tests/test_live_integrations.py` yourself |
| n8n (workflows, executions, webhook trigger) | yes | yes | **no** | a local n8n keeps working in Private mode |
| Generic REST APIs | yes | yes | **no** | base URL, path prefixes and methods fixed by you |
| Webhooks out (optional HMAC) / in (token, optional HMAC) | yes | yes | in: yes (real HTTP endpoint in tests) | incoming webhooks only on 127.0.0.1 |
| SAP OData v2/v4 (metadata, query, read, create, update) | yes (generic) | yes | **no** | CSRF token handling as SAP Gateway documents it |
| Power Automate (HTTP-triggered flows) | yes | yes | **no** | the flow URL contains a signature and is stored as a secret |
| Dataverse (query, create) | yes | yes | **no** | Entra ID app with Dynamics CRM `user_impersonation` |

## How it is protected

- **Nothing is connected by default.** You switch a service on, enter its settings and secrets, and (for Google
  and Microsoft) sign in on the provider's own page. JARVIS never sees your password.
- **Secrets** (tokens, keys, client secrets, flow URLs) go to the Windows Credential Manager (`jarvis:<service>:<kind>`),
  or to the `keyring` library on other systems. If neither works, they stay in memory only (lost on restart),
  and the dashboard says so. There is no plain-file fallback. Secrets are never returned by the API, never logged,
  and are removed from crash reports, diagnostics and the doctor export.
- **Reading** uses the tool `integration_read` (scope *Read from connected services*, default: ask). **Sending,
  creating, changing, deleting** use `integration_write`: always a confirmation showing exactly what will be sent
  (recipients, subject, text, file name, payload). This scope can be *off* or *ask*, never *allow*.
- **What services return is third-party text** (e-mails, issues, files). It is marked as untrusted data; after
  reading it, every further action in the same run needs your approval, so instructions hidden in an e-mail cannot
  make JARVIS act on their own.
- **Network rules:** each connector can reach only its own hosts (redirects are checked; credentials are never
  passed to another host). Plain HTTP only to this computer. Responses are size-limited.
- **Failures:** safe requests (reads) are retried with back-off and `Retry-After`; anything that may have changed
  something is **never** repeated automatically. If the outcome is unknown, JARVIS says so ("check before trying
  again").
- **Private mode:** all connectors are blocked (refused before you are asked), except services on this computer
  (e.g. n8n on 127.0.0.1).
- **Resources:** the number of simultaneous connector calls follows the operating mode (twice the mode's task
  limit; one under resource pressure).

## Setting up each service

Open **Integrations** in the dashboard. Each card shows what is still missing.

### Gmail, Google Calendar, Google Drive
1. Google Cloud Console -> create a project -> enable the Gmail / Calendar / Drive API.
2. *OAuth consent screen*: External (or Internal for Workspace), add yourself as a test user.
3. *Credentials* -> *Create OAuth client ID* -> **Desktop app**. Copy the client ID and client secret.
4. In JARVIS: switch the card on, settings `{"client_id": "<id>.apps.googleusercontent.com"}`, save the secret
   `client_secret`, press **Connect**. Google's page opens; after consent you return to
   `http://127.0.0.1:8000/oauth/callback`.
5. Each Google service is connected separately (one consent per service; scopes are listed in the consent).

### Outlook, Teams, OneDrive, Dataverse
1. Azure portal -> Microsoft Entra ID -> App registrations -> New registration.
2. Authentication -> add platform **Mobile and desktop applications**, redirect URI `http://localhost`;
   *Allow public client flows* = Yes. No client secret is needed (PKCE).
3. API permissions (delegated): Mail.Read, Mail.Send, Calendars.ReadWrite (Outlook); Chat.Read, ChatMessage.Send,
   Team.ReadBasic.All, Channel.ReadBasic.All, ChannelMessage.Read.All, ChannelMessage.Send (Teams; some need admin
   consent in work tenants); Files.ReadWrite (OneDrive); Dynamics CRM user_impersonation (Dataverse).
4. In JARVIS: `{"client_id": "<application id>", "tenant": "common"}` (or `organizations`, `consumers`, your
   tenant ID), then **Connect**.

### GitHub
Public repositories work without a token (60 requests per hour). For private repositories and writing, create a
fine-grained personal access token (choose repositories; Issues read/write, Contents read, Pull requests read) and
save it as secret `token`.

### n8n
Settings `{"base_url": "http://127.0.0.1:5678"}`. For listing workflows and executions save an n8n API key as
`api_key`. Triggering a workflow uses its *Webhook* node's path.

### REST APIs
Settings example:
```json
{"apis": [{"name": "weather", "base_url": "https://api.example.com/v1", "auth": "query", "auth_name": "key",
           "methods": ["GET"], "path_prefixes": ["/forecast"]}]}
```
Save the key as secret `api:weather`. Paths outside the prefixes, other hosts and other methods are refused.

### Outgoing webhooks
`{"outbound": [{"name": "home", "url": "https://hooks.example.com/abc", "signed": true}]}`; with `signed`, save the
HMAC secret as `hook:home` (header `X-JARVIS-Signature: sha256=...`).

### Incoming webhooks
**Integrations -> Incoming webhooks -> Create address.** The address (with its token) is shown once. Other programs
POST JSON to it (on this computer only; up to 256 KB, 120 calls per minute). Optional HMAC check: header
`X-Hub-Signature-256` or `X-JARVIS-Signature` with `sha256=<hex>` keyed with the token. A workflow can start from
an incoming webhook; its body is untrusted data.

### SAP OData
`{"service_root": "https://host/sap/opu/odata/sap/API_BUSINESS_PARTNER/", "odata_version": "v2", "auth": "basic",
"username": "...", "sap_client": "100"}` and secret `password` (or `auth: bearer` + secret `token`). Specific SAP
services (BTP, S/4HANA APIs) can subclass `SapODataConnector` with typed actions.

### Power Automate
Flow trigger *When an HTTP request is received* -> copy the URL. Settings `{"flows": ["report"]}`, secret
`api:report` = the URL. Only Microsoft's flow hosts are reachable.

## For developers: adding a connector
A connector is a class in `app/integrations/services/` with `id`, `title`, `hosts`, an optional `config_model`,
`auth` (`oauth2`, `token`, `api_key`, `basic`, ...), and `actions()` returning typed `Action`s (`read`, `write`,
`send`, `delete`; every non-read action needs a `preview`). Requests go through `ctx.call()`/`ctx.raw()`, which
use the shared HTTP client (allowlist, egress gate, retries, limits). Register it in
`app/integrations/services/__init__.py` and add tests against an imitation in `tests/test_v7_connectors.py`.
New connectors start as `verification = "mocked: ..."` until someone verifies them live.
