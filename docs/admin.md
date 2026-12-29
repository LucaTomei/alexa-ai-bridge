# Admin page

A web page to look after the bridge without a terminal: see whether everything works, read what was asked, try the
assistant by text, decide which home devices it may control, change every setting and run the service. In Italian or
English: the **IT / EN** switch is at the top of every page (the first time, it follows your browser's language).

<p align="center"><img src="images/admin-overview.png" width="85%" alt="Admin page: overview"></p>

| Tab | What it does |
|---|---|
| **Panoramica** | Service, model (and which fallback model is answering, if any), web search and Home Assistant at a glance; questions, average time, slow answers, errors and home actions in the history; one-click checks of the model, the web search and Home Assistant. |
| **Conversazioni** | The latest questions and answers with their time, the home actions they ran and any error. Searchable. Users are anonymised. |
| **Chat di prova** | Talk to the assistant by text, with the same model, tools and rules as on the Echo. Home actions are **simulated** by default: every safety check runs, but nothing is sent to Home Assistant. |
| **Modelli** (*Models*) | The main model and the [fallback ones](providers.md#fallback-models) in the order they are tried, with their state (answering, available, paused and why, last answer), a *check* button for each, a switch to skip one, the pause after a failure, the background check interval and the notification when a model stops answering. |
| **Casa** (*Home*) | Every Home Assistant entity the assistant could control, with what protects it: never controllable by type (locks, alarms, scripts), blocked by the built-in rules, or forbidden by you. One switch forbids an entity, another makes it always ask for a spoken *yes* (they edit `HA_VIETATO` and `HA_GRUPPI` for you). |
| **Automazioni** (*Automations*) | The Home Assistant automations created by voice: switch the feature on or off, see whether the token can write automations, and for each one its summary, last run, an on/off switch and *delete*. Automations made by hand in Home Assistant are never shown ([details](home-assistant.md#automations-by-voice)). |
| **Notifiche** (*Notifications*) | Which events send a notification, the Home Assistant app services to send them to (found automatically), the state of every channel, a *test notification* button and the latest notifications with their result ([details](notifications.md)). |
| **Memoria** (*Memory*) | What the assistant [knows](memory.md) about the people at home, fact by fact: search, edit, add, forget one or all; the recognised voices with their names; the exchanges it reads again; whether it learns by itself, how much it keeps and what it should remember. |
| **Messaggi** (*Messages*) | [Messages by voice](messages.md) on WhatsApp and Telegram: on/off, the spoken yes, signature and hourly limit; the state of each channel and the QR code that links WhatsApp, or a code to type when WhatsApp is on the same phone; the address book, with a test message for each contact. |
| **Configurazione** (*Settings*) | Every setting with its explanation, including the assistant's language. Saving checks the new values, then restarts the service in a few seconds. Keys and tokens are never shown, only whether they are set. |
| **Sistema** (*System*) | Skill ID and the endpoint to paste in the Alexa console, download of the interaction model in both languages, version and update check, restart, answers still waiting, the admin password, *log out everywhere*, settings backup (export and import), and the network settings that live in `.env`. |
| **Registro** (*Log*) | The latest log lines, with a filter for warnings and errors. |

<p align="center">
  <img src="images/admin-home.png" width="49%" alt="Admin page: home safety rules">
  <img src="images/admin-system.png" width="49%" alt="Admin page: system, in English">
</p>
<p align="center">
  <img src="images/admin-conversations.png" width="49%" alt="Admin page: conversations">
  <img src="images/admin-settings.png" width="49%" alt="Admin page: settings">
</p>
<p align="center">
  <img src="images/admin-messages.png" width="49%" alt="Admin page: messages by voice">
  <img src="images/admin-notifications.png" width="49%" alt="Admin page: notifications">
</p>
<p align="center"><img src="images/admin-memory.png" width="49%" alt="Admin page: memory"></p>

## Turn it on

The page is **off** until you set a password of at least 12 characters in `.env`:

```bash
ADMIN_PASSWORD=a-long-password-only-you-know
```

Then `docker compose up -d`. Where you can open it is up to you, and you can combine the options:

| From | Settings in `.env` | Address |
|---|---|---|
| **The server itself** (default) | nothing else | `http://127.0.0.1:8090/admin` on the server, or from your computer through an SSH tunnel: `ssh -L 8090:127.0.0.1:8090 user@server`, then `http://127.0.0.1:8090/admin` |
| **Your home network** | `BRIDGE_BIND=<server LAN IP>`, e.g. `192.168.1.10` | `http://<server-ip>:8090/admin` from any device at home |
| **Anywhere** | `ADMIN_PUBLIC=on` (bundled Caddy) | `https://<PUBLIC_HOST>/admin` |
| **Your own reverse proxy** | `ADMIN_PUBLIC=on` | through the site that already serves `/alexa` |

The service itself refuses `/admin` requests that come through a reverse proxy (they carry `X-Forwarded-*`,
`Forwarded` or `X-Real-IP` headers) unless `ADMIN_PUBLIC=on`, so an existing proxy never publishes the page by
accident. The bundled Caddy also answers 404 on `/admin` unless `ADMIN_PUBLIC` is exactly `on`.

`BRIDGE_BIND` publishes the port on that address. On a home server use its LAN address. **On a VPS do not use
`0.0.0.0`**: the page would be on the internet over plain HTTP, and ports published by Docker bypass firewalls such
as ufw. Use the SSH tunnel or HTTPS instead. `/alexa` is published too, but it only accepts requests signed by Amazon.

A VPN to your home (WireGuard, Tailscale…) gives you the home-network option from anywhere, without publishing the
page on the internet.

## Security

- Off without `ADMIN_PASSWORD`; a password shorter than 12 characters keeps it off (the log says so).
- Passwords are checked one at a time with a one-second pause after each wrong one, so guessing is slow whoever
  tries. After 5 wrong passwords from the same address, that address is refused for 15 minutes; other addresses,
  including yours, are not. Behind the proxy the address is the one the proxy saw, not one the client claims.
- The session cookie is signed with a random key kept in the data volume, never derived from the password. It is
  `HttpOnly`, `SameSite=Strict`, and `Secure` when the page is reached over HTTPS. A session lasts 12 hours from the
  login, however much it is used. *Esci* revokes it on the server, so a copied cookie stops working too. Changing the
  password logs everyone out. Every change needs a CSRF token.
- Strict `Content-Security-Policy`, no external resources, the page cannot be framed.
- Keys and tokens never reach the browser: the page only shows whether they are set, and URLs are shown without
  user names, passwords and query strings. Model answers are never copied into the log.
- The model, Home Assistant and search endpoints must be `http://` or `https://` addresses. Changing the model or
  Home Assistant address requires typing its key or token again in the same save, so a stolen session cannot send
  a stored key to another server.
- Every value is checked before saving (type, length, characters, number ranges, allowed options) and then loaded
  with the startup checks in a separate process: nothing that would stop the service can be saved.

## The password

`ADMIN_PASSWORD` in `.env` turns the page on. You can then change the password from **Sistema**: the new one is
stored as a scrypt hash in the data volume and replaces `ADMIN_PASSWORD` (which must stay set, or the page turns off).
Changing it keeps you logged in and logs out every other session. *"Torna alla password del .env"* goes back.

Forgot the password changed from the page? Remove it on the server and `ADMIN_PASSWORD` from `.env` works again:

```bash
docker compose exec alexa-ai-bridge rm /data/admin-password
```

## Conversation history

Kept in the data volume (`/data/history.json`), so it survives restarts, settings saves and updates, and it collects
the questions from Alexa, the test chat and `scripts/e2e.py` (marked *Test e2e*). `ADMIN_HISTORY` sets how many
questions are kept (default `100`); `ADMIN_HISTORY=0` turns the history off and nothing is written. Amazon user IDs
are replaced by a short anonymous code. *Svuota* deletes it. Without a writable data folder it is kept in memory only.

## How saved settings work

- Settings saved from the page are stored in `/data/settings.json`, in the `bridge_data` Docker volume, and take
  precedence over `.env`. *"Torna al valore del .env"* (or *"Torna al predefinito"* when `.env` does not set it)
  removes the override. Changes not saved yet stay in place when you switch tab or language.
- Changing an address that receives a key (model URL, Home Assistant URL, Brave or Tavily endpoint) asks for that key
  again in the same save (for Home Assistant, the token for automations too, when one is set), and a key from `.env`
  is only ever sent to the address in `.env`: a stolen session cannot redirect a stored key.
- Before saving, the new values are loaded in a separate process with the same checks as at startup: a wrong value
  (a model block without URL, invalid JSON, an invalid regular expression…) is refused and nothing changes.
- After saving, the service restarts its worker in a few seconds. A slow answer still pending is lost.
- `SKILL_ID` can be changed here. The admin password is changed in **Sistema** (it then replaces `ADMIN_PASSWORD`;
  *"Torna alla password del .env"* goes back to it, after typing the current password).
- Running the image without the compose file, Docker creates an anonymous volume for `/data`: settings saved from
  the page are lost when the container is recreated. Mount a named volume (`-v bridge_data:/data`) to keep them.
- After a save the service restarts its worker; a test chat in progress has up to two minutes to finish. The
  conversation history is kept; the log starts again empty.
- A backup (**Sistema → Esporta**) never holds keys or tokens. Importing it on another install leaves out the
  addresses whose key is missing (model, Home Assistant, Brave, Tavily) and says which ones: set them again in
  **Configurazione** together with their key.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `ADMIN_PASSWORD` | – | Turns the page on (12 characters or more) |
| `ADMIN_HISTORY` | `100` | Questions kept in the history; `0` turns it off |
| `BRIDGE_PORT` | `8090` | Port on the host, if 8090 is already in use |
| `BRIDGE_BIND` | `127.0.0.1` | Address the service port is published on (the server's LAN IP = home network too) |
| `ADMIN_PUBLIC` | `off` | `on` allows `/admin` through a reverse proxy (the bundled Caddy or your own) |
