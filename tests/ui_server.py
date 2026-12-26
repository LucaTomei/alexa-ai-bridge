"""Admin page with demo data and login bypassed, for the browser tests (tests/test_admin_ui.py) and for screenshots.

    python tests/ui_server.py <port> <empty data folder>

Never used by the service. Model, search and Home Assistant are not contacted."""
import os, sys, time

os.environ.update(SKILL_ID="amzn1.ask.skill.demo", LLM_BASE_URL="https://api.anthropic.com/v1", LLM_API_KEY="demo-secret-key",
                  LLM_MODEL="claude-haiku-5-5", HOME_CITY="Roma", HA_URL="https://homeassistant.local:8123",
                  HA_TOKEN="demo-secret-token", ADMIN_PASSWORD="demo-password-123", DATA_DIR=sys.argv[2], APP_VERSION="1.0.0",
                  PUBLIC_HOST="alexa.example.org", HA_GRUPPI="cover.tutte", HA_VIETATO=r"^switch\.irrigazione(?:\s|$)",
                  HA_AUTOMAZIONI="1", NOTIFY_HA="mobile_app_telefono", NOTIFY_TELEGRAM_TOKEN="demo-secret-telegram",
                  NOTIFY_TELEGRAM_CHAT="123456", LLM_2_BASE_URL="http://cliproxyapi:8317/v1", LLM_2_MODEL="gpt-5-mini",
                  LLM_2_API_KEY="demo-secret-cliproxy", LLM_CONTROLLO="0", MEMORIA_AUTO="1",
                  WHATSAPP_URL="http://waha:3000", WHATSAPP_KEY="demo-secret-whatsapp", MSG_FIRMA="Inviato con Alexa da {nome}")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import app as A  # noqa: E402
import admin  # noqa: E402
import home_tools  # noqa: E402
from flask import session  # noqa: E402


@A.app.before_request
def _accesso_demo():
    if not admin.autenticato():
        session.update(admin=True, csrf="demo", sid="demo", login=time.time(), pw=admin._impronta())


@A.app.after_request
def _incorniciabile(r):
    # the demo page may be framed by /demo-frame (same origin): headless Chrome cannot open a window narrower than 500 px
    r.headers["Content-Security-Policy"] = r.headers.get("Content-Security-Policy", "").replace("frame-ancestors 'none'", "frame-ancestors 'self'")
    return r


@A.app.get("/demo-frame/<int:larghezza>/<scheda>")
def _cornice(larghezza, scheda):
    """The admin page at phone width; after loading, reports how far it scrolls sideways (0 = it fits)."""
    return ("<!doctype html><body style='margin:0'><iframe id=f src='/admin#%s' width=%d height=844 style='border:0'></iframe>"
            "<p id=esito></p><script>setTimeout(function(){var d=document.getElementById('f').contentDocument.documentElement;"
            "document.getElementById('esito').textContent='OVERFLOW='+(d.scrollWidth-d.clientWidth)},2500)</script>"
            % (scheda, larghezza))


ora = time.time()
for fa, origine, domanda, risposta, durata, azioni in [
    (3400, "alexa", "che tempo fa domani", "Domani a Roma sole al mattino e qualche nuvola dal pomeriggio, massima di 21 gradi.", 4.2, []),
    (3100, "alexa", "accendi la luce dello studio", "Fatto, ho acceso la luce dello studio.", 3.1, ["light.turn_on light.studio"]),
    (3050, "alexa", "spegnila", "Spenta.", 2.4, ["light.turn_off light.studio"]),
    (2400, "alexa", "chi ha vinto la partita ieri sera", "La Roma ha vinto due a uno in casa, con il gol decisivo nel finale.", 9.8, []),
    (1800, "alexa", "chiudi tutte le tapparelle", "Vuoi che chiuda tutte le tapparelle di casa?", 3.6, []),
    (1790, "alexa", "si'", "Fatto, ho chiuso tutte le tapparelle.", 2.9, ["cover.close_cover cover.tutte"]),
    (900, "chat", "apri la porta di casa", "Per sicurezza non posso aprire la porta di casa da qui.", 2.2, []),
    (300, "alexa", "come si cucina il risotto alla milanese", "Fai tostare il riso nel burro con la cipolla, sfuma col vino "
     "bianco, poi aggiungi il brodo un mestolo alla volta e lo zafferano a metà cottura. Manteca con burro e parmigiano.", 3.8, []),
]:
    admin.aggiungi_voce({"t": ora - fa, "utente": "4f2a9c1e" if origine == "alexa" else "chat", "origine": origine,
                          "domanda": domanda, "risposta": risposta, "errore": None, "durata": durata, "azioni": azioni})
admin.AVVIO = ora - 2 * 86400 - 3600
_stati = [{"entity_id": e, "state": st, "attributes": {"friendly_name": n}} for e, st, n in [
    ("light.studio", "on", "Luce studio"), ("light.salone", "off", "Luce salone"), ("cover.tutte", "open", "Tutte le tapparelle"),
    ("cover.camera", "open", "Tapparella camera"), ("climate.salone", "heat", "Clima salone"), ("switch.irrigazione", "off", "Irrigazione"),
    ("switch.cancello", "off", "Cancello"), ("lock.porta", "locked", "Porta di casa"), ("scene.notte", "scening", "Scena notte"),
    ("script.allarme", "off", "Attiva allarme")]]
_stati += [{"entity_id": e, "state": st, "attributes": {"friendly_name": n, "id": i, "last_triggered": u}} for e, st, n, i, u in [
    ("automation.alexa_luce_cucina_al_mattino", "on", "Alexa: Luce cucina al mattino", "aab_1731600000000", "2026-11-15T06:05:00+00:00"),
    ("automation.alexa_tapparelle_al_tramonto", "off", "Alexa: Tapparelle al tramonto", "aab_1731500000000", None),
    ("automation.irrigazione_notte", "on", "Irrigazione notte", "1690000000000", None)]]      # made by hand: never shown
home_tools._registro_cambia(lambda d: d.update({
    "aab_1731600000000": {"nome": "Luce cucina al mattino", "creata": ora - 86400,
                          "riassunto": "alle 07:05, solo lun, mer, ven: light.turn_on Luce studio {\"brightness_pct\": 40}"},
    "aab_1731500000000": {"nome": "Tapparelle al tramonto", "creata": ora - 3 * 86400,
                          "riassunto": "30 minuti prima del tramonto: cover.close_cover Tapparella camera"},
    "aab_1731400000000": {"nome": "Clima la sera", "creata": ora - 5 * 86400,
                          "riassunto": "quando Clima salone diventa off: climate.turn_on Clima salone"}}))
home_tools.permessi_automazioni = lambda: True
import notifiche  # noqa: E402
notifiche.servizi_ha = lambda: ["mobile_app_telefono", "mobile_app_tablet", "persistent_notification",
                                 "alexa_media_echo_show_5_seconda_generazione_della_cucina"]
notifiche.ULTIME.extend([
    {"t": ora - 1795, "evento": "confermate", "testo": "Eseguito dopo il tuo sì: cover.close_cover su Tutte le tapparelle.",
     "esiti": {"ha": "ok", "telegram": "ok"}},
    {"t": ora - 900, "evento": "bloccate", "testo": "Bloccato: il modello ha chiesto lock.unlock lock.porta, non è permesso.",
     "esiti": {"ha": "ok", "telegram": "HTTP 401"}}])
home_tools.stati = lambda: _stati
A.llm.modelli = lambda timeout=8, f=None: [{"id": "claude-haiku-5-5", "nome": "Claude Haiku 5.5"},
                                           {"id": "claude-sonnet-5-5", "nome": "Claude Sonnet 5.5"}] if not f or f.n == 1 else \
    [{"id": "gpt-5-mini", "nome": ""}, {"id": "gemini-3-flash", "nome": ""}]
# the main model ran out of credit an hour ago: the fallback one is answering
A.llm.SALUTE.update({1: {"giu": True, "fino": ora + 240, "errore": "HTTP 429: Quota exhausted for this account", "t_errore": ora - 60,
                         "t_ok": ora - 3700, "controllo": False},
                     2: {"giu": False, "fino": 0.0, "errore": None, "t_errore": None, "t_ok": ora - 55, "controllo": False}})
A.llm.ULTIMO.update(n=2, t=ora - 55)
import memoria  # noqa: E402
for testo, persona in [("prende il caffè senza zucchero", "Luca"), ("Anna è la sorella di Luca e vive con lui", "Anna"),
                       ("il gatto si chiama Miro", ""), ("il sabato mattina vanno in piscina", "")]:
    memoria.aggiungi(testo, persona, "voce" if persona else "auto")
memoria.imposta_voce("a1b2c3d4e5f6a7b8", "Luca")
memoria.imposta_persona(None)
memoria.registra_scambio("che tempo fa domani", "Domani a Roma sole al mattino.")
import messaggi  # noqa: E402
messaggi.salva_contatto({"nome": "Anna Bianchi", "alias": ["mia sorella"], "whatsapp": "+39 333 1234567", "telegram": "987654321"})
messaggi.salva_contatto({"nome": "Famiglia", "telegram": "-1001234567890"})
messaggi.salva_contatto({"nome": "Marco", "whatsapp": "+39 347 7654321"})
A.log.info("demo: admin page ready")
A.app.run(host="127.0.0.1", port=int(sys.argv[1]), threaded=True)
