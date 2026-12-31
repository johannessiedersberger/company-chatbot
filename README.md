# Company Chatbot

Local Docker Compose setup: [LibreChat](https://www.librechat.ai/) with Keycloak login, search over a
folder of PDFs, and read-only access to HubSpot CRM.

```
Browser ──► LibreChat :3080 ──► Claude API
   │            ├──► docs-mcp ──► ./documents (read-only)
   │            ├──► hubspot-mcp ──► HubSpot API
   │            └──► MongoDB (users, chats)
   └──► Keycloak :8443 (login)
```

## Start

Needs Docker with Compose, `openssl`, and about 2 GB of free RAM.

1. `./setup.sh` creates `.env` with random secrets and a local TLS certificate.
2. In `.env`, set `ANTHROPIC_API_KEY` and `HUBSPOT_ACCESS_TOKEN` (the chatbot also starts without the latter).
3. Put PDFs into `documents/`, or point `DOCUMENTS_DIR` in `.env` to another folder.
4. `docker compose up -d --build`
5. Open <https://keycloak.localhost:8443> once and accept the certificate warning (or import
   `certs/ca.crt` into your browser), then open <http://localhost:3080>.

| Login | Password in `.env` | Access |
| - | - | - |
| `demo` | `DEMO_USER_PASSWORD` | user |
| `demo-admin` | `DEMO_ADMIN_PASSWORD` | LibreChat admin |
| `demo-noaccess` | `DEMO_USER_PASSWORD` | refused, lacks the role |
| `admin` (only at <https://keycloak.localhost:8443>) | `KEYCLOAK_ADMIN_PASSWORD` | Keycloak admin console |

## HubSpot token

In HubSpot: **Development > Keys > Service keys > Create service key**. A private app token also works.
Select only these scopes:

`crm.objects.contacts.read`, `crm.objects.companies.read`, `crm.objects.deals.read`,
`crm.objects.tickets.read`, `crm.objects.owners.read`, `crm.schemas.contacts.read`,
`crm.schemas.companies.read`, `crm.schemas.deals.read`

Apply a changed `.env` with `docker compose up -d`.

## Good to know

- **Permissions:** every chatbot user can query all indexed PDFs and everything the HubSpot token can
  read. Individual HubSpot or file permissions are not applied.
- **Data flow:** questions, PDF excerpts and CRM records used in an answer are sent to the Claude API.
- **PDF search** is by keyword. New, changed and deleted files are picked up within about 15 seconds.
  Scans without a text layer are not searchable until they have been through OCR.
- **Users** are managed in Keycloak, realm `company`. Give them the role `chatbot-user`.
  `keycloak/realm-company.json` is only imported on the first start.
- **Model and prompt** are in `librechat/librechat.yaml`; restart with `docker compose restart librechat`.
  A different model must also be listed in `ANTHROPIC_MODELS`.
- **Not included:** searching files that users upload in the chat (needs LibreChat's RAG API and an
  embeddings provider).
- **Reset everything**, including chats and users: `docker compose down -v`

This setup is for local use. Production needs at least real certificates, HTTPS for LibreChat, Keycloak
in production mode with PostgreSQL, MongoDB authentication and backups.
