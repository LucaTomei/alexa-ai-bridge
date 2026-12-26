"""Alexa AI Bridge - web service for a custom Alexa skill that talks to any AI model.

Verifies every request from Amazon (signature, certificate chain, timestamp, skill ID), asks the model
(Anthropic Messages API or any OpenAI-compatible endpoint, see llm.py) and speaks the answer.
See docs/ for the full design. User-facing strings are Italian: the skill is it-IT."""
import os, re, json, time, base64, hashlib, logging, posixpath, threading, urllib.error, urllib.request, warnings
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit
from xml.sax.saxutils import escape
from flask import Flask, request, jsonify, abort
import certifi
from cryptography import x509
from cryptography.x509 import DNSName
from cryptography.x509.verification import PolicyBuilder, Store
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.utils import CryptographyDeprecationWarning
import impostazioni  # noqa: F401  (first: applies the settings saved from the admin page)
import lingua as L
import llm
import web_search as web
import home_tools as casa
import notifiche
import memoria
import admin

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("alexa-ai-bridge")
if not os.environ.get("SKILL_ID", "").strip():
    raise SystemExit("SKILL_ID is not set: copy .env.example to .env and fill it in (see docs/setup.md)")

SKILL_ID = os.environ["SKILL_ID"].strip()
MAXH = max(1, int(os.environ.get("HISTORY_TURNS") or "8"))
CODE_RELAY_URL = os.environ.get("CODE_RELAY_URL", "").rstrip("/")

# code-mode: coding-intent detection word sets
_CODE_VERBS = frozenset({"create", "build", "write", "generate", "implement", "make",
                          "scaffold", "refactor", "add", "fix", "update", "delete", "remove"})
_CODE_NOUNS = frozenset({"endpoint", "route", "api", "function", "class", "module",
                          "component", "migration", "schema", "controller", "service",
                          "model", "file", "script", "app", "test", "database", "table",
                          "feature", "interface", "type", "hook", "plugin", "config",
                          "button", "form", "page", "menu", "authentication", "auth",
                          "login", "register", "signup", "profile", "dashboard",
                          "notification", "webhook", "socket", "queue", "cache",
                          "middleware", "validator", "task", "job", "worker",
                          "handler", "event", "repository", "command", "deploy"})
_QUESTION_WORDS = frozenset({"how", "why", "what", "when", "where", "which", "who",
                               "is", "are", "does", "can", "could", "would", "should",
                               "do", "did"})

_proyectos_cache = {}
_proyectos_ts    = 0.0
_proyecto_activo = {}   # uid → {"name": str, "path": str}
_ACTIVE_PROJECT_FILE = "/data/active_project.json"

def _load_active_projects():
    try:
        with open(_ACTIVE_PROJECT_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

_proyecto_activo.update(_load_active_projects())

def sistema():
    return os.environ.get("SYSTEM_PROMPT") or L.t("system")

def istruzioni_turno():
    return os.environ.get("ISTRUZIONI_TURNO") or L.t("turno")

# ---------- Amazon request verification (mandatory for a self-hosted skill endpoint)
def _radici():
    with open(certifi.where(), "rb") as f:
        pem = f.read()
    out = []
    with warnings.catch_warnings():   # a few old roots have non-RFC serial numbers: harmless, but noisy
        warnings.simplefilter("ignore", CryptographyDeprecationWarning)
        for blocco in re.findall(rb"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", pem, re.S):
            try:
                out.append(x509.load_pem_x509_certificate(blocco))
            except Exception:
                pass
    return Store(out)

ROOTS = _radici()
_cache = {}

def url_cert_ok(u):
    try:
        p = urlsplit(u)
        porta = p.port
    except ValueError:
        return False
    if p.scheme.lower() != "https" or (p.hostname or "").lower() != "s3.amazonaws.com":
        return False
    if porta not in (None, 443):
        return False
    return posixpath.normpath(p.path).startswith("/echo.api/")

def scarica(u):
    return urllib.request.urlopen(u, timeout=5).read()

def cert_amazon(u):
    c = _cache.get(u)
    if c and c[1] > time.time():
        return c[0]
    leaf = verifica_catena(x509.load_pem_x509_certificates(scarica(u)))
    _cache[u] = (leaf, time.time() + 3600)
    return leaf

def verifica_catena(certs, quando=None):
    """Validate Amazon's chain (leaf first) against the public roots: SAN echo-api.amazon.com, server auth, dates."""
    pb = PolicyBuilder().store(ROOTS)
    if quando is not None:
        pb = pb.time(quando)
    pb.build_server_verifier(DNSName("echo-api.amazon.com")).verify(certs[0], certs[1:])
    return certs[0]

def richiesta_valida(body, headers, dati):
    u, s = headers.get("SignatureCertChainUrl", ""), headers.get("Signature-256", "")
    if not u or not s or not url_cert_ok(u):
        return "intestazioni di firma mancanti o non valide"
    try:
        cert_amazon(u).public_key().verify(base64.b64decode(s), body, padding.PKCS1v15(), hashes.SHA256())
    except Exception as e:
        return "firma non valida: %s" % e
    try:
        ts = datetime.fromisoformat(dati["request"]["timestamp"].replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
    except Exception:
        return "timestamp mancante"
    if abs((datetime.now(timezone.utc) - ts).total_seconds()) > 150:
        return "richiesta troppo vecchia"
    app_id = (dati.get("session") or {}).get("application", {}).get("applicationId") \
        or dati.get("context", {}).get("System", {}).get("application", {}).get("applicationId")
    if app_id != SKILL_ID:
        return "skill diversa"
    return None

# ---------- model
WEB = web.backend(llm.API)          # None | native | searxng | brave | tavily
# fallback models in the OpenAI format cannot use Claude's native search: they get the client-side one, if configured
WEB_CLIENT = WEB if WEB != "native" else (web.backend("openai") if any(f.api == "openai" for f in llm.RISERVE) else None)
HOME_TZ = web.HOME_TZ

try:
    _TZ = ZoneInfo(HOME_TZ)
except Exception:
    log.warning("unknown HOME_TIMEZONE=%r: using UTC+1 (install tzdata or fix the name)", HOME_TZ)
    _TZ = timezone(timedelta(hours=1))

def adesso():
    return L.data(datetime.now(_TZ))

def web_attivo():
    if WEB == "native":
        return llm.STATO["web_nativo"]
    return bool(WEB) and llm.STATO["strumenti"]

def casa_attiva():
    return casa.ATTIVO and llm.STATO["strumenti"]

def con_istruzioni(history):
    """Voice rules, date and tool hints go in the last user turn (not only in the system prompt: some gateways
    replace or prepend their own). They are never stored in the conversation."""
    h = [dict(m) for m in history]
    if h and h[-1]["role"] == "user":
        dove = (L.t("casa_a") % web.HOME_CITY) if web.HOME_CITY else ""
        extra = (L.t("oggi") % adesso()) + dove + (L.t("usa_web") if web_attivo() else "") + \
            (L.t("usa_casa") if casa_attiva() else "") + (L.t("usa_automazioni") if casa_attiva() and casa.automazioni_attive() else "") + \
            (L.t("usa_memoria") if memoria.ATTIVA and llm.STATO["strumenti"] else "") + memoria.contesto(history[:-1]) + "]"
        h[-1]["content"] = istruzioni_turno() + "\n" + extra + "\n\n" + h[-1]["content"]
    return h

def esegui_strumento(nome, argomenti):
    if nome == web.NOME_STRUMENTO:
        return web.cerca(argomenti.get("query", ""), WEB if WEB not in (None, "native") else WEB_CLIENT)
    if nome in memoria.NOMI_STRUMENTI:
        return memoria.esegui(nome, argomenti)
    if nome == "gestisci_progetti" and CODE_RELAY_URL:
        return _esegui_gestisci_progetti(argomenti)
    return casa.esegui_strumento(nome, argomenti)

def ask_llm(history, timeout=60):
    ultima = history[-1]["content"] if history and history[-1]["role"] == "user" else ""
    prima = history[-2]["content"] if len(history) > 1 and history[-2]["role"] == "assistant" else ""
    chiesto = isinstance(prima, str) and L.NOTA_AZIONI.sub("", prima).strip().endswith("?")   # "Vuoi che le chiuda tutte?"
    turno = hashlib.sha256(json.dumps(history, sort_keys=True, default=str).encode()).hexdigest()   # same for a retry
    casa.imposta_domanda(ultima if isinstance(ultima, str) else "", chiesto, turno)
    fatte = len(casa.azioni_fatte())    # actions of this request only: a reused thread may still hold older ones
    relay_tools = _relay_strumenti() if CODE_RELAY_URL else []
    altri = (casa.strumenti() if casa.ATTIVO else []) + memoria.strumenti() + relay_tools
    strumenti = ([web.strumento()] if WEB not in (None, "native") else []) + altri
    nativo = web.NATIVO if WEB == "native" else None
    # a fallback model of the other format: Claude's native search only works with Claude
    per_api = {"openai": (([web.strumento()] if WEB_CLIENT not in (None, "native") else []) + altri, None)} if WEB == "native" else None
    return llm.chiedi(sistema(), con_istruzioni(history), strumenti, esegui_strumento, nativo=nativo, timeout=timeout,
                      irreversibile=lambda: len(casa.azioni_fatte()) > fatte, per_api=per_api)

def impara(domanda, risposta):
    """After an answer, in the same background thread: keep the exchange and learn what it teaches (memory)."""
    try:
        memoria.registra_scambio(domanda, risposta)
        if memoria.da_imparare(domanda):
            memoria.impara(domanda, risposta, lambda system, messaggi: llm.chiedi(system, messaggi, [], None, timeout=30,
                                                                                   silenzioso=True))
    except Exception as e:
        log.warning("memory: %s", type(e).__name__)

def pulisci(t):
    t = L.NOTA_AZIONI.sub("", t)
    t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffe\uffff]", " ", t)   # not allowed in SSML: Alexa would refuse the answer
    t = re.sub(r"https?://\S+", "", t)   # URLs read poorly aloud ("https colon slash slash...")
    t = re.sub(r"[*_~#`>|\\]+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > 700:
        end = max((m.end() for m in re.finditer(r"[.!?]\s", t[:700])), default=None)
        t = t[:end].rstrip() if end and end > 300 else t[:700].rsplit(" ", 1)[0] + "."
    return t

_PAUSA_SSML = re.compile(r'(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÀÈÌÒÙÄÖÜ])')

def _ssml(testo):
    """Wrap in SSML with 250 ms breaks at sentence boundaries for more natural Alexa TTS."""
    parts = _PAUSA_SSML.split(testo)
    return '<speak>%s</speak>' % ' <break time="250ms"/> '.join(escape(p) for p in parts if p)

def risposta(testo, ascolta=None, attr=None, fine=False):
    r = {"outputSpeech": {"type": "SSML", "ssml": _ssml(testo)}, "shouldEndSession": fine}
    if ascolta and not fine:
        r["reprompt"] = {"outputSpeech": {"type": "SSML", "ssml": _ssml(ascolta)}}
    return {"version": "1.0", "sessionAttributes": attr or {}, "response": r}

# ---------- slow answers: the model keeps working in the background, the user asks "allora?" (so?) to hear it
ATTESA = float(os.environ.get("ATTESA_MAX", "6.0"))            # beyond this, Alexa says "I'm thinking, ask me in a moment"
TIMEOUT_LUNGO = float(os.environ.get("LLM_TIMEOUT_LUNGO", "120"))
CONSERVA = 900                                                # pending answers are kept for 15 minutes
PAROLE_ATTESA = L.PAROLE_ATTESA
_lavori, _lock = {}, threading.Lock()

def pendente(sid):
    """The pending job for this session, if any and not older than CONSERVA."""
    with _lock:
        lav = _lavori.get(sid)
        if lav and time.time() - lav["t"] > CONSERVA:
            del _lavori[sid]
            return None
        return lav

def pendente_uid(uid):
    """Scan for any pending job by userId (used at LaunchRequest to surface a cross-session background job)."""
    with _lock:
        now = time.time()
        expired = [k for k, v in _lavori.items() if now - v["t"] > CONSERVA]
        for k in expired:
            del _lavori[k]
        return next((v for v in _lavori.values() if v.get("uid") == uid), None)

def scarta(lav):
    """Forget this job, but only if it is still the current one for its session."""
    with _lock:
        if _lavori.get(lav["sid"]) is lav:
            del _lavori[lav["sid"]]

def utente(d):
    return ((d.get("session") or {}).get("user") or {}).get("userId") \
        or d.get("context", {}).get("System", {}).get("user", {}).get("userId") or "anonimo"

def sid_lavoro(d):
    """Session-scoped key for _lavori: prevents collisions between simultaneous invocations from the same account."""
    sid = (d.get("session") or {}).get("sessionId")
    return sid if sid else utente(d)

def calcola(lav):
    t0 = lav["t"]
    L.imposta(lav.get("lingua"))         # the background thread answers in the language of the question
    memoria.imposta_persona(lav.get("persona"))
    memoria.imposta_prova(lav["uid"] == "e2e-test")
    casa.azzera_azioni()
    if lav.get("code_relay"):
        _calcola_codice(lav)
    else:
        try:
            q = lav["hist"][-1]["content"] if lav["hist"] else ""
            log.debug("query: %.200s", q)
            r = pulisci(ask_llm(lav["hist"], timeout=TIMEOUT_LUNGO))
            if not r and casa.azioni_fatte():
                r = L.t("fatto")  # the actions ran: asking again could repeat them (a toggle would undo itself)
            elif not r:
                log.info("risposta vuota, riprovo")
                r = pulisci(ask_llm(lav["hist"], timeout=TIMEOUT_LUNGO))
            if r:
                log.debug("response: %.200s", r)
                lav["risposta"] = r
                lav["azioni"] = casa.azioni_fatte()
                log.info("domanda risposta in %.1f s", time.time() - t0)
            else:
                lav["errore"] = "risposta vuota"
        except Exception as e:
            lav["errore"] = str(e)[:200]
    if lav["errore"]:
        log.warning("modello: %s (%.1f s)", lav["errore"], time.time() - t0)
        notifiche.notifica("errori", L.t("n_errore") % lav["errore"][:150])
    lav["durata"] = time.time() - t0
    try:
        admin.registra(lav, lav["uid"], "alexa")   # before the answer is handed over: the history is never behind
    except Exception as e:
        log.warning("admin: history not saved (%s)", e)
    finally:
        lav["evento"].set()                        # whatever happens, the answer is never stuck
    if not lav.get("code_relay") and lav["risposta"] and lav["uid"] != "e2e-test":
        impara(lav["hist"][-1]["content"], lav["risposta"])

class _RelayHTTPError(RuntimeError):
    """Relay returned a non-2xx status. Carries .http_code and .description for structured error handling."""
    def __init__(self, code, reason, description=""):
        msg = "relay: HTTP %d %s" % (code, reason)
        if description:
            msg += ": " + description
        super().__init__(msg)
        self.http_code = code
        self.description = description


def _relay_json(url, data=None, timeout=10, method=None):
    """HTTP request to the relay service, return parsed JSON.
    Raises _RelayHTTPError (a RuntimeError subclass) on non-2xx with .http_code/.description set."""
    try:
        body = json.dumps(data).encode() if data is not None else None
        headers = {"Content-Type": "application/json"} if body else {}
        m = method or ("POST" if body is not None else "GET")
        req = urllib.request.Request(url, data=body, headers=headers, method=m)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        description = ""
        try:
            description = json.loads(e.read()).get("description", "")
        except Exception:
            pass
        raise _RelayHTTPError(e.code, e.reason, description) from e
    except Exception as e:
        raise RuntimeError("relay: %s" % e) from e

def _relay_strumenti():
    """Tool definition for project management, included in the LLM call when the relay is active."""
    return [{
        "name": "gestisci_progetti",
        "description": (
            "Add, remove, or list Claude Code projects. Only call this when the user explicitly asks to "
            "manage the project list (e.g. 'add a project', 'remove project X', 'list my projects'). "
            "Do NOT call for coding tasks or general questions."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "azione": {
                    "type": "string",
                    "enum": ["aggiungi", "rimuovi", "lista"],
                    "description": "aggiungi=add new project, rimuovi=remove existing, lista=show all"
                },
                "nome": {
                    "type": "string",
                    "description": (
                        "Project name: lowercase letters, digits, hyphens only (e.g. 'my-app', 'limpiomx'). "
                        "Required for aggiungi and rimuovi. Convert spaces and special chars before passing."
                    )
                },
                "percorso": {
                    "type": "string",
                    "description": (
                        "Absolute path to the project directory on the host (e.g. 'C:/Users/marce/MyApp'). "
                        "Optional for aggiungi when a default root is configured. Omit for rimuovi and lista."
                    )
                }
            },
            "required": ["azione"]
        }
    }]


def _esegui_gestisci_progetti(argomenti):
    """Handle the gestisci_progetti tool call: add/remove/list projects via the relay."""
    global _proyectos_ts
    azione = (argomenti.get("azione") or "").strip()
    nome   = re.sub(r"[^a-z0-9_-]", "", (argomenti.get("nome") or "").strip().lower())
    percorso = (argomenti.get("percorso") or "").strip()

    if azione == "lista":
        _proyectos_ts = 0  # force refresh so the list is always current
        progetti = get_proyectos()
        if not progetti:
            return "No projects configured yet."
        lines = ["Projects:"] + ["  %s → %s" % (k, v) for k, v in sorted(progetti.items())]
        return "\n".join(lines)

    if not nome:
        return "Project name is required."

    if azione == "aggiungi":
        try:
            data = _relay_json(CODE_RELAY_URL + "/projects",
                               {"name": nome, "path": percorso or None}, timeout=10)
            _proyectos_ts = 0
            created = " (directory created)" if data.get("created") else ""
            return ("Project '%s' added at %s%s. "
                    "Say 'switch to %s' to start working on it.") % (
                        data["name"], data["path"], created, data["name"])
        except RuntimeError as e:
            code = getattr(e, "http_code", None)
            if code == 409:
                return "A project named '%s' already exists. Use a different name or remove it first." % nome
            if code == 400:
                return "Cannot add project: %s" % (getattr(e, "description", None) or "invalid request")
            return str(e)

    if azione == "rimuovi":
        try:
            data = _relay_json(CODE_RELAY_URL + "/projects/" + nome, timeout=10, method="DELETE")
            _proyectos_ts = 0
            return "Project '%s' removed (was at %s)." % (nome, data.get("path", "?"))
        except RuntimeError as e:
            code = getattr(e, "http_code", None)
            if code == 404:
                return "Project '%s' not found. Use 'lista' to see available projects." % nome
            return str(e)

    return "Unknown action '%s'. Use aggiungi, rimuovi, or lista." % azione


def get_proyectos():
    global _proyectos_cache, _proyectos_ts
    if CODE_RELAY_URL and time.time() - _proyectos_ts > 300:
        try:
            data = _relay_json(CODE_RELAY_URL + "/projects", timeout=3)
            if isinstance(data, dict):
                _proyectos_cache = {k.lower(): v for k, v in data.items()}
                _proyectos_ts = time.time()
        except Exception as e:
            log.debug("get_proyectos: %s", e)
    return _proyectos_cache

def get_active_project(uid):
    return _proyecto_activo.get(uid)

def set_active_project(uid, name, path):
    _proyecto_activo[uid] = {"name": name, "path": path}
    try:
        with open(_ACTIVE_PROJECT_FILE, "w", encoding="utf-8") as f:
            json.dump(_proyecto_activo, f)
    except Exception as e:
        log.debug("save active projects: %s", e)

def detecta_intento_codice(q):
    words = re.sub(r"[^a-z ]", " ", q.lower()).split()
    if words and words[0] in _QUESTION_WORDS:
        return False
    ws = set(words)
    return bool(ws & _CODE_VERBS and ws & _CODE_NOUNS)

def detecta_cambio_proyecto(q):
    """Return (name, path) if utterance is a project-switch command, else None."""
    q_low = q.lower().strip()
    patterns = [
        r"\bswitch to\s+(\w+)",
        r"\bwork on\s+(\w+)",
        r"\bopen\s+(\w+)\s+project",
        r"\bchange to\s+(\w+)",
        r"\bset project\s+(?:to\s+)?(\w+)",
        r"\buse\s+(\w+)\s+project",
        r"\b(\w+)\s+project\s*$",
    ]
    for pat in patterns:
        m = re.search(pat, q_low)
        if m:
            name = m.group(1)
            proyectos = get_proyectos()
            if name in proyectos:
                return (name, proyectos[name])
            for key in proyectos:
                if name in key or key in name:
                    return (key, proyectos[key])
    return None

def detecta_query_proyecto(q):
    q_low = q.lower()
    return any(p in q_low for p in ["what project", "which project", "current project",
                                     "what are we working", "what am i working"])

def _calcola_codice(lav):
    cmd, cwd = lav["code_cmd"], lav["code_cwd"]
    try:
        data = _relay_json(CODE_RELAY_URL + "/run", {"cmd": cmd, "cwd": cwd}, timeout=15)
        job_id = data["job_id"]
    except Exception as e:
        lav["errore"] = str(e)
        return
    deadline = lav["t"] + TIMEOUT_LUNGO
    while time.time() < deadline:
        try:
            result = _relay_json(CODE_RELAY_URL + "/result/" + job_id, timeout=10)
        except Exception:
            time.sleep(5)
            continue
        status = result.get("status")
        if status == "done":
            lav["risposta"] = pulisci(result.get("summary") or "Done.")
            log.info("code job done in %.1f s: %s", time.time() - lav["t"], lav["risposta"][:80])
            return
        if status == "error":
            lav["errore"] = result.get("error") or "Claude Code error"
            return
        time.sleep(5)
    lav["errore"] = "Claude Code timed out after %ds" % int(TIMEOUT_LUNGO)

# intents whose opening word Alexa removes but the model needs: it is put back ("ricordati" + "che il sabato...")
APERTURE = {"RicordaIntent": ("ricordati", "remember"), "TiRicordiIntent": ("ti ricordi", "do you remember"),
            "DimenticaIntent": ("dimentica", "forget"), "PresentaIntent": ("mi chiamo", "my name is")}

def persona(d):
    """The personId of the voice Alexa recognised (voice profiles and skill personalization), or None."""
    return ((d.get("context") or {}).get("System", {}).get("person") or {}).get("personId")

def avvia(sid, uid, hist, chi=None):
    lav = {"sid": sid, "hist": hist, "evento": threading.Event(), "risposta": None, "errore": None, "t": time.time(),
           "uid": uid, "lingua": L.attuale(), "persona": chi}
    with _lock:
        for k in [k for k, v in _lavori.items() if time.time() - v["t"] > CONSERVA]:
            del _lavori[k]
        _lavori[sid] = lav
    threading.Thread(target=calcola, args=(lav,), daemon=True).start()
    return lav

def avvia_codice(sid, uid, cmd, cwd, chi=None):
    lav = {"sid": sid, "hist": [{"role": "user", "content": cmd}],
           "evento": threading.Event(), "risposta": None, "errore": None, "t": time.time(),
           "uid": uid, "lingua": L.attuale(), "persona": chi,
           "code_relay": True, "code_cmd": cmd, "code_cwd": cwd, "azioni": []}
    with _lock:
        for k in [k for k, v in _lavori.items() if time.time() - v["t"] > CONSERVA]:
            del _lavori[k]
        _lavori[sid] = lav
    threading.Thread(target=calcola, args=(lav,), daemon=True).start()
    return lav

def consegna(lav, attr, inizio=""):
    with _lock:
        if _lavori.get(lav["sid"]) is lav:
            del _lavori[lav["sid"]]
    if lav["risposta"]:
        if not lav.get("code_relay"):
            nota = ("\n[%s: %s]" % (L.t("azioni"), "; ".join(lav["azioni"]))) if lav.get("azioni") else ""
            attr["h"] = (lav["hist"] + [{"role": "assistant", "content": lav["risposta"] + nota}])[-MAXH:]
        return risposta(inizio + lav["risposta"], L.t("altro"), attr)
    if lav.get("code_relay") and lav.get("errore"):
        return risposta("Claude Code ran into a problem: " + pulisci(lav["errore"])[:100], L.t("cosa_vuoi"), attr)
    return risposta(L.t("fallita"), L.t("cosa_vuoi"), attr)

def ancora(attr, prima_volta):
    if prima_volta:
        return risposta(L.t("penso"), L.t("vuoi_risposta"), attr)
    return risposta(L.t("penso_ancora"), L.t("vuoi_risposta"), attr)

def chiedi_risposta(sid, attr, resta):
    lav = pendente(sid)
    if not lav:
        return risposta(L.t("nessuna_attesa"), L.t("cosa_vuoi"), attr)
    if lav["evento"].wait(timeout=max(resta, 0)):
        return consegna(lav, attr)
    return ancora(attr, False)


def _gestisci_codice(q, uid, sid, attr, d, resta):
    """Route code-mode voice commands. Returns a response dict, or None to fall through to the LLM."""
    switch = detecta_cambio_proyecto(q)
    if switch:
        name, path = switch
        set_active_project(uid, name, path)
        return risposta("Now working on %s." % name, L.t("cosa_vuoi"), attr)
    if detecta_query_proyecto(q):
        p = get_active_project(uid)
        pname = p["name"] if p else "no project selected"
        return risposta("Active project: %s." % pname, L.t("cosa_vuoi"), attr)
    if detecta_intento_codice(q):
        p = get_active_project(uid)
        if not p:
            return risposta(
                "Please set a project first. Say: switch to, followed by your project name.",
                L.t("cosa_vuoi"), attr)
        lav = avvia_codice(sid, uid, q, p["path"], persona(d))
        if lav["evento"].wait(timeout=max(resta(), 0)):
            return consegna(lav, attr)
        log.info("code job lento: lo tengo da parte")
        return ancora(attr, True)
    return None

def gestisci(d, t_req=None):
    t_req = t_req or time.time()
    resta = lambda: ATTESA - (time.time() - t_req)
    rq = d.get("request", {})
    L.imposta(L.da_locale(rq.get("locale")) if L.SCELTA == "auto" and rq.get("locale") else None)
    tipo = rq.get("type")
    attr = (d.get("session") or {}).get("attributes") or {}
    uid = utente(d)
    sid = sid_lavoro(d)
    if tipo == "LaunchRequest":
        lav = pendente_uid(uid)
        finito = bool(lav) and lav["evento"].is_set()     # read once: the job may finish meanwhile
        if finito and lav["risposta"]:
            return consegna(lav, attr, L.t("risposta_prima"))
        if finito:
            scarta(lav)    # failed in the background: forget it, or a later "si'" would hear the error
        elif lav:
            return risposta(L.t("penso_prima"), L.t("cosa_fare"), attr)
        return risposta(L.t("benvenuto"), L.t("cosa_vuoi"), attr)
    if tipo in ("SessionEndedRequest", "System.ExceptionEncountered"):   # Alexa ignores any speech here
        if tipo == "System.ExceptionEncountered":
            log.warning("Alexa reported an error: %s", json.dumps(rq.get("error"), ensure_ascii=False)[:300])
        return {"version": "1.0", "response": {}}
    if tipo != "IntentRequest":
        return risposta(L.t("ciao"), fine=True)
    nome = rq.get("intent", {}).get("name")
    if nome in ("AMAZON.StopIntent", "AMAZON.CancelIntent", "AMAZON.NavigateHomeIntent"):
        return risposta(L.t("ciao"), fine=True)
    if nome == "AMAZON.HelpIntent":
        return risposta(L.t("aiuto"), L.t("cosa_vuoi"), attr)
    lav = pendente(sid)
    in_sospeso = lav is not None
    q_sino = None
    if nome == "AMAZON.YesIntent" and not in_sospeso:
        q_sino = L.t("si")  # answer to a question from the model (e.g. confirming an action)
    elif nome == "AMAZON.NoIntent" and not in_sospeso:
        q_sino = L.t("no")
    elif nome in ("AttesaIntent", "AMAZON.YesIntent"):
        return chiedi_risposta(sid, attr, resta())
    if nome == "AMAZON.NoIntent" and not q_sino:
        scarta(lav)
        return risposta(L.t("va_bene"), L.t("cosa_vuoi"), attr)
    if nome not in ("AskIntent", "FraseBreveIntent") and nome not in APERTURE and not q_sino:
        return risposta(L.t("non_capito") + L.t("aiuto"), L.t("cosa_vuoi"), attr)
    slots = rq.get("intent", {}).get("slots") or {}
    q = q_sino or (slots.get("query") or {}).get("value") or (slots.get("frase") or {}).get("value")
    if q and nome in APERTURE and not q_sino:
        q = APERTURE[nome][1 if L.attuale() == "en" else 0] + " " + q
    if not q:
        return risposta(L.t("ripeti"), L.t("ripeti_breve"), attr)
    if not q_sino and q.strip().lower().strip("?!. ") in PAROLE_ATTESA and pendente(sid):
        return chiedi_risposta(sid, attr, resta())
    if CODE_RELAY_URL and nome not in APERTURE:
        _r = _gestisci_codice(q, uid, sid, attr, d, resta)
        if _r is not None:
            return _r
    lav = avvia(sid, uid, (attr.get("h") or [])[-MAXH:] + [{"role": "user", "content": q}], persona(d))
    if lav["evento"].wait(timeout=max(resta(), 0)):
        return consegna(lav, attr)
    log.info("risposta lenta: la tengo da parte")
    return ancora(attr, True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 512 * 1024     # Alexa requests are a few KB: a huge body is refused before it is read
admin.configura(app)


@app.before_request
def _lingua_pulita():
    L.imposta(None)        # threads are reused: a request never inherits the language of the previous one
    memoria.imposta_persona(None)
    memoria.imposta_prova(False)

@app.post("/alexa")
def alexa():
    t_req = time.time()
    if not request.headers.get("Signature-256") or not url_cert_ok(request.headers.get("SignatureCertChainUrl", "")):
        log.warning("richiesta rifiutata: intestazioni di firma mancanti o non valide")
        abort(400)
    body = request.get_data()
    try:
        d = json.loads(body)
    except Exception:
        abort(400)
    errore = richiesta_valida(body, request.headers, d)
    if errore:
        log.warning("richiesta rifiutata: %s", errore)
        abort(400)
    return jsonify(gestisci(d, t_req))

llm.avvia_controllo()


def _warmup():
    time.sleep(5)
    try:
        llm.chiedi(sistema(), [{"role": "user", "content": "hi"}], [], None, timeout=20, silenzioso=True)
        log.info("warmup: model pre-loaded")
    except Exception:
        pass

if llm.CONTROLLO > 0:
    threading.Thread(target=_warmup, daemon=True, name="warmup").start()

if CODE_RELAY_URL:
    def _relay_startup_check():
        time.sleep(3)
        try:
            _relay_json(CODE_RELAY_URL + "/health", timeout=3)
            log.info("code relay: online at %s", CODE_RELAY_URL)
        except Exception:
            log.warning("code relay: unreachable at %s — run start_relay.bat to enable code mode", CODE_RELAY_URL)
    threading.Thread(target=_relay_startup_check, daemon=True, name="relay-check").start()


@app.get("/health")
def health():
    return jsonify(ok=True)
