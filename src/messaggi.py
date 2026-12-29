"""Messages by voice: "manda un messaggio WhatsApp ad Anna: arrivo tardi".

- Only to the people in the address book (DATA_DIR/contacts.json, readable by the service only, edited in the admin page):
  the model sees their names, never a number, and cannot write to anybody else.
- Nothing leaves without a spoken yes to the message that was read back (MSG_CONFERMA; same check as the automations).
- Telegram: a bot of yours writes (a person has to press Start on it once). WhatsApp: your own number, through a gateway
  you run, WAHA or Evolution API, linked with a QR code like WhatsApp Web.

A message is never sent twice: a redirect is refused, and an attempt whose outcome is unknown is not repeated."""
import collections, difflib, http.client, json, logging, os, re, socket, tempfile, threading, time, unicodedata, urllib.error, urllib.request
from urllib.parse import quote
import home_tools as casa
import impostazioni
import lingua as L
import memoria
import notifiche

log = logging.getLogger("alexa-ai-bridge")
NOME_STRUMENTO = "invia_messaggio"
CANALI = ("whatsapp", "telegram")
NOMI_CANALI = {"whatsapp": "WhatsApp", "telegram": "Telegram"}


def _env(nome, predefinito=""):
    return (os.environ.get(nome) or predefinito).strip()


ATTIVI = _env("MSG_ATTIVI", "1").lower() not in ("0", "false", "no", "off")
CONFERMA = _env("MSG_CONFERMA", "1").lower() not in ("0", "false", "no", "off")
MAX_ORA = int(_env("MSG_MAX_ORA", "20"))
FIRMA = _env("MSG_FIRMA")
TELEGRAM_URL = notifiche.TELEGRAM_URL
TELEGRAM_TOKEN = _env("MSG_TELEGRAM_TOKEN") or notifiche.TELEGRAM_TOKEN      # the bot of the notifications also writes
WHATSAPP_TIPO = _env("WHATSAPP_TIPO", "waha")
WHATSAPP_URL, WHATSAPP_KEY = _env("WHATSAPP_URL").rstrip("/"), _env("WHATSAPP_KEY")
WHATSAPP_SESSIONE = _env("WHATSAPP_SESSIONE", "default")
FILE = os.path.join(impostazioni.DATA_DIR, "contacts.json")
MAX_CONTATTI = 200
LUNGHEZZA = 1000                      # characters of a message
RIPETIZIONE = 60                      # seconds: the same message to the same person is not sent again
TIMEOUT = 15
_lock = threading.Lock()
_stato = {"rotto": False, "inviati": collections.deque(), "recenti": {}}


class Errore(Exception):
    """A message that did not leave: the text is for the user, without addresses or keys."""


class Incerto(Exception):
    """No answer in time: the message may have left."""


# ---------- address book
def _pulito(v, n):
    return " ".join(re.sub(r"[\x00-\x1f\x7f\[\]]", " ", v if isinstance(v, str) else "").split())[:n].strip()


def _chiave(nome):
    """A name as it is compared: no accents, no case, no punctuation."""
    t = unicodedata.normalize("NFKD", nome or "").casefold()
    return " ".join(re.findall(r"\w+", "".join(c for c in t if not unicodedata.combining(c))))


def numero_whatsapp(v):
    """'+39 333 123 4567' -> '+393331234567', a group ID as it is; None if it is not valid. The international prefix is
    required: without it the message could reach a stranger in another country."""
    v = (v or "").strip()
    if re.fullmatch(r"\d[\d-]{5,40}@g\.us", v):
        return v
    if not re.fullmatch(r"(?:\+|00)[\d\s().\-/]+", v):
        return None
    n = re.sub(r"\D", "", v.replace("(0)", ""))      # +44 (0) 7700...: that zero is only for calls inside the country
    n = n[2:] if v.startswith("00") else n
    return "+" + n if re.fullmatch(r"[1-9]\d{7,14}", n) else None


def chat_telegram(v):
    v = (v or "").strip()
    return v if re.fullmatch(r"-?[1-9]\d{0,19}", v) else None


def contatti():
    """The address book, always well formed: a hand-edited or damaged file never breaks an answer."""
    try:
        with open(FILE, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, list):
            raise ValueError("not a list")
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        if not _stato["rotto"]:
            log.warning("messages: %s cannot be read (%s): it will be kept aside as contacts.json.broken", FILE, type(e).__name__)
        _stato["rotto"] = True
        return []
    out = []
    for x in d:
        if not isinstance(x, dict) or not isinstance(x.get("id"), str) or not _pulito(x.get("nome"), 60):
            continue
        testo = lambda k, x=x: x.get(k) if isinstance(x.get(k), str) else ""
        alias = x.get("alias") if isinstance(x.get("alias"), list) else []
        out.append({"id": x["id"], "nome": _pulito(x["nome"], 60), "alias": [a for a in (_pulito(a, 60) for a in alias) if a],
                    "whatsapp": numero_whatsapp(testo("whatsapp")) or "", "telegram": chat_telegram(testo("telegram")) or "",
                    "preferito": testo("preferito") if testo("preferito") in CANALI else ""})
    return out


def _scrivi(elenco):
    if _stato["rotto"]:                   # never overwrite what could not be read: keep it for the owner
        try:
            os.replace(FILE, FILE + ".broken")
        except OSError:
            pass
        _stato["rotto"] = False
    fd, tmp = tempfile.mkstemp(dir=impostazioni.DATA_DIR, prefix=".contacts-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(elenco, f, ensure_ascii=False, indent=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, FILE)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def salva_contatto(d):
    """Add a contact (without id) or change one. Returns (contact, None) or (None, why not: a text key, its argument)."""
    nome = _pulito(d.get("nome"), 60)
    alias = [a for a in dict.fromkeys(_pulito(a, 60) for a in d.get("alias") or []) if a and _chiave(a) != _chiave(nome)][:10]
    if not _chiave(nome):
        return None, ("msg_senza_nome", None)
    whatsapp, telegram = numero_whatsapp(d.get("whatsapp")), chat_telegram(d.get("telegram"))
    if (d.get("whatsapp") or "").strip() and not whatsapp:
        return None, ("msg_numero", None)
    if (d.get("telegram") or "").strip() and not telegram:
        return None, ("msg_chat", None)
    if not whatsapp and not telegram:
        return None, ("msg_senza_recapito", None)
    with _lock:
        elenco = contatti()
        cid = d.get("id") or ""
        if cid and not any(c["id"] == cid for c in elenco):
            return None, ("msg_non_trovato", None)
        if not cid and len(elenco) >= MAX_CONTATTI:
            return None, ("msg_troppi_contatti", MAX_CONTATTI)
        usati = {_chiave(n): c["nome"] for c in elenco if c["id"] != cid for n in [c["nome"]] + c["alias"]}
        for n in [nome] + alias:
            if _chiave(n) in usati:       # two people with one name: a message could go to the wrong one
                return None, ("msg_nome_usato", n)
        preferito = d.get("preferito") if d.get("preferito") in CANALI else ""
        c = {"id": cid or os.urandom(5).hex(), "nome": nome, "alias": alias, "whatsapp": whatsapp or "", "telegram": telegram or "",
             "preferito": preferito}
        _scrivi([c if x["id"] == cid else x for x in elenco] if cid else elenco + [c])
    return c, None


def elimina_contatto(cid):
    with _lock:
        elenco = contatti()
        resto = [c for c in elenco if c["id"] != cid]
        if len(resto) == len(elenco):
            return False
        _scrivi(resto)
        return True


def trova(nome):
    """The contacts this name may mean: exactly one when it is clear."""
    q, elenco = _chiave(nome), contatti()
    if not q:
        return []
    nomi = lambda c: [_chiave(n) for n in [c["nome"]] + c["alias"]]
    esatti = [c for c in elenco if q in nomi(c)]
    if esatti:
        return esatti
    parole = set(q.split())
    return [c for c in elenco if any(parole <= set(n.split()) for n in nomi(c))]


# ---------- channels
def configurati():
    return {"whatsapp": bool(WHATSAPP_URL), "telegram": bool(TELEGRAM_TOKEN)}


def canali_di(c):
    """The channels this contact can be reached on now, the preferred one first."""
    pronti = configurati()
    out = [k for k in CANALI if pronti[k] and c[k]]
    return sorted(out, key=lambda k: k != c["preferito"])


def attivi():
    return ATTIVI and any(canali_di(c) for c in contatti())


class _NienteRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):       # a POST followed as a GET would look sent, and the key would go elsewhere
        return None


_apri = urllib.request.build_opener(_NienteRedirect).open


def _spiega(e):
    """The reason in the body of an HTTP error ("chat not found", "session is not ready"), or just its code."""
    try:
        d = json.loads(e.read(20000))
        r = d.get("response") if isinstance(d.get("response"), dict) else {}
        m = d.get("description") or r.get("message") or d.get("message") or d.get("error")
        m = m if isinstance(m, str) else json.dumps(m, ensure_ascii=False) if m else ""
    except Exception:
        m = ""
    m = _pulito(re.sub(r"https?://\S+", "", m), 120)
    for segreto in (WHATSAPP_KEY, TELEGRAM_TOKEN):
        m = m.replace(segreto, "***") if segreto else m
    return "HTTP %d%s" % (e.code, ": " + m if m else "")


def _richiesta(url, corpo=None, intestazioni=None, metodo=None, timeout=TIMEOUT):
    h = dict({"User-Agent": notifiche.UA, "Accept": "application/json"}, **(intestazioni or {}))
    if corpo is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, None if corpo is None else json.dumps(corpo, ensure_ascii=False).encode("utf-8"), h, method=metodo)
    try:
        with _apri(req, timeout=timeout) as r:
            grezzo = r.read(2_000_000)
    except urllib.error.HTTPError as e:
        raise Errore(_spiega(e)) from None
    except urllib.error.URLError as e:
        if isinstance(e.reason, (TimeoutError, socket.timeout)):
            raise Incerto(L.t("msg_tempo")) from None
        raise Errore(notifiche._errore(e)) from None
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise Incerto(type(e).__name__) from None        # the request left, the answer did not come back whole
    try:
        return json.loads(grezzo) if grezzo else {}
    except ValueError:
        return {}


def _telegram(metodo, corpo=None, timeout=TIMEOUT):
    r = _richiesta("%s/bot%s/%s" % (TELEGRAM_URL, TELEGRAM_TOKEN, metodo), corpo if corpo is not None else {}, timeout=timeout)
    if not isinstance(r, dict) or r.get("ok") is not True:
        raise Errore(_pulito(r.get("description") if isinstance(r, dict) else "", 120) or L.t("msg_risposta_strana"))
    return r.get("result")


def _whatsapp(percorso, corpo=None, metodo=None, timeout=TIMEOUT):
    chiave = {("apikey" if WHATSAPP_TIPO == "evolution" else "X-Api-Key"): WHATSAPP_KEY} if WHATSAPP_KEY else {}
    return _richiesta(WHATSAPP_URL + percorso, corpo, chiave, metodo, timeout)


def _sessione():
    return quote(WHATSAPP_SESSIONE, safe="")


def _consegna(canale, c, testo):
    """Send; raises Errore (not sent) or Incerto (unknown)."""
    if canale == "telegram":
        _telegram("sendMessage", {"chat_id": int(c["telegram"]), "text": testo})
    elif WHATSAPP_TIPO == "evolution":
        n = c["whatsapp"]
        r = _whatsapp("/message/sendText/" + _sessione(), {"number": n.lstrip("+"), "text": testo})
        if not (isinstance(r, dict) and r.get("key")):
            raise Errore(L.t("msg_risposta_strana"))
    else:
        n = c["whatsapp"]
        r = _whatsapp("/api/sendText", {"session": WHATSAPP_SESSIONE, "chatId": n if "@" in n else n.lstrip("+") + "@c.us", "text": testo})
        if not (isinstance(r, dict) and r):
            raise Errore(L.t("msg_risposta_strana"))


def stato_canale(canale):
    """Is the channel ready? {"ok", "dettaglio", "collega": WhatsApp waits for its QR code}. Raises Errore or Incerto."""
    if canale == "telegram":
        me = _telegram("getMe", timeout=8) or {}
        return {"ok": True, "dettaglio": "@" + _pulito(str(me.get("username") or "bot"), 60), "collega": False}
    if WHATSAPP_TIPO == "evolution":
        r = _whatsapp("/instance/connectionState/" + _sessione(), timeout=8)
        s = (r.get("instance") or {}).get("state") if isinstance(r, dict) and isinstance(r.get("instance"), dict) else None
        return {"ok": s == "open", "dettaglio": str(s or L.t("msg_sessione_assente")), "collega": s in ("close", "connecting")}
    try:
        r = _whatsapp("/api/sessions/" + _sessione(), timeout=8)
    except Errore as e:
        if not str(e).startswith("HTTP 404"):
            raise
        return {"ok": False, "dettaglio": L.t("msg_sessione_assente"), "collega": True}
    s = str(r.get("status") or "?") if isinstance(r, dict) else "?"
    return {"ok": s == "WORKING", "dettaglio": s, "collega": s in ("STOPPED", "FAILED", "SCAN_QR_CODE", "STARTING")}


_QR = re.compile(r"[A-Za-z0-9+/=\s]{100,1500000}")


_CODICE = re.compile(r"([A-Z0-9]{4})-?([A-Z0-9]{4})")


def _codice(r, campo):
    m = _CODICE.fullmatch(str(r.get(campo) or "").strip().upper()) if isinstance(r, dict) else None
    return "-".join(m.groups()) if m else None


def collega_whatsapp(numero=None, nuovo=False):
    """Start the WhatsApp session if needed. {"ok": already linked, "qr": data URL of the code to scan, or None: not ready yet}.
    With a number (+39...): "codice", the eight characters to type on that phone, instead of the QR code; `nuovo` starts the
    session again, because a code lives only as long as the session waits and that time may be almost over."""
    s = stato_canale("whatsapp")
    if s["ok"] or not s["collega"]:
        return dict(s, qr=None)
    if WHATSAPP_TIPO == "evolution":
        r = _whatsapp("/instance/connect/" + _sessione() + ("?number=" + numero.lstrip("+") if numero else ""))
        if numero:
            if isinstance(r, dict) and isinstance(r.get("pairingCodeError"), str) and r["pairingCodeError"]:
                raise Errore(_pulito(r["pairingCodeError"], 120))
            return dict(s, qr=None, codice=_codice(r, "pairingCode"))
        b64 = r.get("base64") if isinstance(r, dict) else None
    else:
        if s["dettaglio"] == L.t("msg_sessione_assente"):
            _whatsapp("/api/sessions", {"name": WHATSAPP_SESSIONE, "start": True})
        elif s["dettaglio"] == "FAILED" or (numero and nuovo and s["dettaglio"] == "SCAN_QR_CODE"):
            _whatsapp("/api/sessions/%s/restart" % _sessione(), {})
        elif s["dettaglio"] == "STOPPED":
            _whatsapp("/api/sessions/%s/start" % _sessione(), {})
        if s["dettaglio"] != "SCAN_QR_CODE" or (numero and nuovo):
            return dict(s, qr=None)       # starting: the page asks again in a moment
        if numero:
            return dict(s, qr=None, codice=_codice(_whatsapp("/api/%s/auth/request-code" % _sessione(), {"phoneNumber": numero.lstrip("+")}), "code"))
        r = _whatsapp("/api/%s/auth/qr" % _sessione())
        b64 = r.get("data") if isinstance(r, dict) else None
    b64 = b64.split(",", 1)[-1] if isinstance(b64, str) else ""
    return dict(s, qr="data:image/png;base64," + "".join(b64.split()) if _QR.fullmatch(b64) else None)


def chat_recenti():
    """Who wrote to the Telegram bot lately (their chat ID is what a contact needs)."""
    out = {}
    for u in _telegram("getUpdates", {"timeout": 0, "limit": 100}, timeout=8) or []:
        for v in u.values() if isinstance(u, dict) else []:
            c = v.get("chat") if isinstance(v, dict) else None
            if isinstance(c, dict) and isinstance(c.get("id"), int):
                nome = c.get("title") or " ".join(x for x in (c.get("first_name"), c.get("last_name")) if isinstance(x, str))
                out[c["id"]] = {"id": str(c["id"]), "nome": _pulito(nome, 60) or str(c["id"])}
    return list(out.values())[::-1]


# ---------- sending
def _firmato(testo):
    if not FIRMA:
        return testo
    firma = FIRMA
    if "{nome}" in firma:
        nome = memoria.nome_voce(memoria.voce_attuale())
        if not nome:                      # an unknown voice: no signature rather than half of one
            return testo
        firma = firma.replace("{nome}", nome)
    return testo + "\n" + firma


def _prenota(chiave):
    """Take one of this hour's messages; returns why not (a text key) or None."""
    with _lock:
        ora, s = time.time(), _stato
        s["recenti"] = {k: t for k, t in s["recenti"].items() if ora - t < RIPETIZIONE}
        while s["inviati"] and ora - s["inviati"][0] > 3600:
            s["inviati"].popleft()
        if chiave in s["recenti"]:
            return "msg_gia"
        if len(s["inviati"]) >= MAX_ORA:
            return "msg_troppi"
        s["recenti"][chiave] = ora
        s["inviati"].append(ora)


def _libera(chiave):
    with _lock:
        _stato["recenti"].pop(chiave, None)


def invia(destinatario, testo, canale=None, confermato=False):
    """What the model asked for: find the person, read the message back, and send it only after a yes."""
    # line breaks are for the eye: the message is dictated, and the same one must be recognised after the yes
    testo = _pulito(testo, LUNGHEZZA + 1)
    if not testo:
        return L.t("msg_vuoto")
    if len(testo) > LUNGHEZZA:
        return L.t("msg_lungo") % LUNGHEZZA
    trovati = trova(destinatario if isinstance(destinatario, str) else "")
    if len(trovati) > 1:
        return L.t("msg_ambiguo") % ", ".join(c["nome"] for c in trovati[:8])
    if not trovati:
        nomi = {_chiave(n): c["nome"] for c in contatti() for n in [c["nome"]] + c["alias"]}
        vicini = difflib.get_close_matches(_chiave(destinatario if isinstance(destinatario, str) else ""), list(nomi), 3, 0.6)
        return L.t("msg_sconosciuto") % _pulito(destinatario, 60) + \
            (L.t("msg_forse") % ", ".join(dict.fromkeys(nomi[v] for v in vicini)) if vicini else "")
    c = trovati[0]
    possibili = canali_di(c)
    canale = canale.strip().lower() if isinstance(canale, str) and canale.strip() else None
    if canale and canale not in possibili:
        altri = ", ".join(NOMI_CANALI[k] for k in possibili)
        return L.t("msg_canale") % (c["nome"], NOMI_CANALI.get(canale, _pulito(canale, 20)), altri or "-")
    if not possibili:
        return L.t("msg_irraggiungibile") % c["nome"]
    canale = canale or possibili[0]
    chiave = "msg:%s:%s:%s" % (c["id"], canale, _chiave(testo) or testo)
    if CONFERMA and not casa._confermata(chiave, confermato):
        return L.t("msg_conferma") % (NOMI_CANALI[canale], c["nome"], testo)
    if casa.simulazione():
        casa.registra_azione("[simulata] %s -> %s" % (NOMI_CANALI[canale], c["nome"]))
        return L.t("msg_inviato") % (NOMI_CANALI[canale], c["nome"])
    errore = _prenota(chiave)
    if errore:
        return L.t(errore)
    try:
        _consegna(canale, c, _firmato(testo))
    except Errore as e:
        _libera(chiave)                   # it did not leave: it can be tried again at once
        log.warning("message on %s not sent: %s", canale, e)
        notifiche.notifica("messaggi", L.t("n_messaggio_no") % (NOMI_CANALI[canale], c["nome"], e))
        return L.t("msg_fallito") % (NOMI_CANALI[canale], e)
    except Incerto as e:
        log.warning("message on %s: outcome unknown (%s)", canale, e)
        casa.registra_azione("%s -> %s (?)" % (NOMI_CANALI[canale], c["nome"]))      # never repeated by another model
        notifiche.notifica("messaggi", L.t("n_messaggio_forse") % (NOMI_CANALI[canale], c["nome"]))
        return L.t("msg_incerto") % (NOMI_CANALI[canale], c["nome"])
    log.info("message sent on %s", canale)                    # neither who nor what in the log
    casa.registra_azione("%s -> %s" % (NOMI_CANALI[canale], c["nome"]))
    notifiche.notifica("messaggi", L.t("n_messaggio") % (NOMI_CANALI[canale], c["nome"]))
    return L.t("msg_inviato") % (NOMI_CANALI[canale], c["nome"])


def prova(cid, canale):
    """A test message to a contact, from the admin page. Raises Errore or Incerto."""
    c = next((x for x in contatti() if x["id"] == cid), None)
    if not c or canale not in canali_di(c):
        raise Errore(L.t("msg_non_trovato"))
    _consegna(canale, c, L.t("msg_prova"))


# ---------- the tool for the model
def strumenti():
    if not attivi():
        return []
    elenco = "; ".join("%s%s: %s" % (c["nome"], " (%s)" % ", ".join(c["alias"]) if c["alias"] else "", "/".join(canali_di(c)))
                       for c in contatti() if canali_di(c))
    props = {"destinatario": {"type": "string", "description": L.t("msg_dest_desc") + elenco},
             "testo": {"type": "string", "description": L.t("msg_testo_desc")},
             "canale": {"type": "string", "enum": [k for k in CANALI if configurati()[k]], "description": L.t("msg_canale_desc")}}
    if CONFERMA:
        props["confermato"] = {"type": "boolean"}
    return [{"name": NOME_STRUMENTO, "description": L.t("msg_desc") + (L.t("msg_desc_conferma") if CONFERMA else ""),
             "parameters": {"type": "object", "properties": props, "required": ["destinatario", "testo"]}}]


def esegui(a):
    if not ATTIVI:
        return L.t("msg_spenti")
    return invia(a.get("destinatario"), a.get("testo"), a.get("canale"), a.get("confermato") is True)
