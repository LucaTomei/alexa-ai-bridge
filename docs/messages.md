# Messages by voice

Optional. Write to the people in your address book on **WhatsApp** and **Telegram**:

> *"Manda un messaggio ad Anna: arrivo tardi."* … *"Scrivo ad Anna su WhatsApp: arrivo tardi. Va bene?"* … *"Sì."*<br>
> *"Avvisa la famiglia su Telegram che la cena è pronta."*

Everything is in the admin page, **Messaggi** tab: on/off, the spoken yes, the signature, the hourly limit, the state of
each channel, the QR code that links WhatsApp, and the address book. Addresses and keys are in **Configurazione**, group
**Messaggi**; each setting can also go in `.env` ([reference](setup.md#configuration-reference)).

<p align="center"><img src="images/admin-messages.png" width="85%" alt="Messages tab: settings, channels and address book"></p>

It only sends: answers arrive on your phone as usual, Alexa does not read them.

## Telegram

A bot of yours writes the messages.

1. Create a bot with [@BotFather](https://t.me/BotFather) and paste its token in **Configurazione → Messaggi**
   (`MSG_TELEGRAM_TOKEN`). If you already use a bot for the [notifications](notifications.md), leave it empty: that one is used.
2. Whoever has to receive opens the bot and presses **Start**: Telegram does not let a bot write first. For a group, add
   the bot to it and write something there that starts with `/`.
3. **Messaggi** tab → *Chi ha scritto al bot* lists them: a click fills in their chat ID.

If the bot is already used by another program (Home Assistant, for example), that list can be empty or answer *HTTP 409*:
get the chat ID from that program instead. Sending works anyway.

## WhatsApp

WhatsApp has no official way to write from a personal number. The bridge uses a **gateway you run**, linked to your
number like WhatsApp Web:

| `WHATSAPP_TIPO` | Gateway | `WHATSAPP_SESSIONE` |
|---|---|---|
| `waha` (default) | [WAHA](https://waha.devlike.pro) | the session, `default` |
| `evolution` | [Evolution API](https://doc.evolution-api.com) v2 | the instance (create it there first) |

> ⚠️ Neither is an official WhatsApp service. A few personal messages are usually fine, but WhatsApp can restrict a number
> that sends many, or to strangers. If you cannot risk your number, use Telegram.
>
> Meta's official API is not supported on purpose: it writes from a business number, and more than 24 hours after a
> person's last message it only accepts templates approved by Meta.

**With the bundled WAHA** (1.4 GB of disk, 300-500 MB of memory), in `.env`:

```bash
WHATSAPP_URL=http://waha:3000
WHATSAPP_KEY=<openssl rand -hex 32>
# WAHA_IMAGE=devlikeapro/waha:gows-arm      # only on ARM, e.g. a Raspberry Pi
```

```bash
docker compose --profile whatsapp up -d     # or add whatsapp to COMPOSE_PROFILES
```

`WHATSAPP_KEY` has to be in `.env`, not only in the admin page: the WAHA container reads it from there.

**With a gateway you already have**, set its type, address, key and session in **Configurazione → Messaggi**. The bridge
runs in a container: use an address it can reach (the server's LAN address, not `localhost`).

Then, in the **Messaggi** tab:

- **Collega con il QR**: on the phone *WhatsApp → Linked devices → Link a device*, and scan it; or
- **Collega con il numero**, when the page is open on the phone that has WhatsApp: type its number, get an eight-character
  code, and enter it in *WhatsApp → Settings → Linked devices → Link a device → Link with phone number*. It lasts a couple
  of minutes.

## Address book

Each contact has a name (as you say it), other names if you like (*mia sorella*), a WhatsApp number and/or a Telegram
chat ID, and which one to use when you do not say. Numbers need the international prefix (`+39 …`): without it a message
could reach a stranger in another country. A WhatsApp group works with its ID (`…@g.us`). Two contacts cannot share a
name, and when a name may mean two people Alexa asks which one. *Prova* sends a test message.

## Safety

- **Nothing leaves without a yes** to the message that was read back. The service checks it, not the model: a different
  text or person, or a "yes" the model gives itself, asks again. `MSG_CONFERMA=0` turns this off: then a misheard
  message leaves at once, and a web page read by the model could try to have one sent to your contacts.
- **Only the address book**: the model sees names and channels, never a number, and cannot write to anybody else.
- **Never twice**: the same message to the same person is not repeated within a minute, no fallback model tries again
  after a message, and when the gateway does not answer in time Alexa says that it may or may not have left.
- At most `MSG_MAX_ORA` (20) messages per hour.
- The address book is in `contacts.json` in the data volume, readable by the service only, and is not in the settings
  backup. The log never says who or what. The text of a message goes through your model provider, like everything you say.
- The bundled WAHA publishes no port. Its volume (`waha_data`) holds the linked session: whoever reads it can use your
  WhatsApp. To cut it off, remove the device from *Linked devices* on the phone.
- In the test chat of the admin page messages are simulated, like the home actions, unless you turn the simulation off.
- The `messaggi` [notification](notifications.md) (off by default) tells you when a message left or could not.

## If it does not work

| What you see | Why |
|---|---|
| Alexa does not know how to send messages | no channel is set up, or no contact has a number for it; or the new interaction model was not built |
| *HTTP 401* | wrong key or token |
| *HTTP 422* or *Non collegato* | the WhatsApp session is not linked: **Collega con il QR**. Until then WAHA takes about ten seconds to refuse a message, so Alexa says she is thinking: ask *"allora?"* |
| *chat not found*, *bot can't initiate conversation* | that person has not pressed **Start** on the bot |
| *ConnectionRefusedError*, *gaierror*, *Name or service not known* | wrong address, or the gateway is not running |
