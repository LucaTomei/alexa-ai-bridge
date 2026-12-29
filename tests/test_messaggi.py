"""Messages by voice: address book, spoken yes, Telegram, WAHA and Evolution API (fake servers), admin page."""
import json, os, socket, stat, threading, time
import pytest
from conftest import _server, tool_use, final, last_tool_result, LLM, APP, HOME, NOTIF, MEMORIA, ADMIN, IMPOSTAZIONI, LLM_MOD
import messaggi as M
import lingua as L

QR = "iVBORw0KGgo" + "A" * 200


class Gateway:
    def __init__(self):
        self.reset()

    def reset(self):
        self.calls, self.stato, self.errore, self.attesa, self.updates = [], "WORKING", None, 0, []
        self.codice = "ABCD1234"

    def get(self, h):
        self.calls.append(("GET", h.path, None))
        if h.path.startswith(("/instance/", "/message/")):
            if h.headers.get("apikey") != "chiave-wa":
                return 401, {"status": 401, "error": "Unauthorized"}
            if h.path == "/instance/connectionState/casa%20mia":
                return 200, {"instance": {"instanceName": "casa mia", "state": self.stato}}
            return 200, {"base64": "data:image/png;base64," + QR, "code": "x", "pairingCode": GW.codice if "?number=" in h.path else None}
        if h.headers.get("X-Api-Key") != "chiave-wa":
            return 401, {"message": "Unauthorized"}
        if h.path == "/api/sessions/default":
            return (200, {"name": "default", "status": self.stato}) if self.stato else (404, {"message": "Session not found"})
        if h.path == "/api/default/auth/qr":
            return 200, {"mimetype": "image/png", "data": QR}
        return 404, {}

    def post(self, h, b):
        self.calls.append(("POST", h.path, b))
        time.sleep(self.attesa)
        if self.errore:
            return self.errore
        if h.path.startswith("/bot"):
            if not h.path.startswith("/bottg-bot/"):
                return 401, {"ok": False, "description": "Unauthorized"}
            if h.path.endswith("/getMe"):
                return 200, {"ok": True, "result": {"username": "casa_bot"}}
            if h.path.endswith("/getUpdates"):
                return 200, {"ok": True, "result": self.updates}
            return 200, {"ok": True, "result": {"message_id": 1}}
        if h.path == "/api/sendText":
            return 201, {"id": "true_39@c.us_AA"}
        if h.path == "/message/sendText/casa%20mia":
            return 201, {"key": {"id": "BB"}}
        if h.path == "/api/default/auth/request-code":
            return 201, {"code": "ABCD-1234"}
        if h.path == "/api/sessions":
            self.stato = "SCAN_QR_CODE"
        if h.path.endswith(("/start", "/restart")):
            self.stato = "STARTING"
        return 201, {"name": "default"}

    def inviati(self):
        return [(p, b) for m, p, b in self.calls if "end" in p and m == "POST"]


GW = Gateway()
PORTA = _server(get=GW.get, post=GW.post)


@pytest.fixture(autouse=True)
def canali(monkeypatch):
    GW.reset()
    url = "http://127.0.0.1:%d" % PORTA
    for k, v in dict(ATTIVI=True, CONFERMA=True, MAX_ORA=20, FIRMA="", TELEGRAM_URL=url, TELEGRAM_TOKEN="tg-bot", WHATSAPP_TIPO="waha",
                     WHATSAPP_URL=url, WHATSAPP_KEY="chiave-wa", WHATSAPP_SESSIONE="default").items():
        monkeypatch.setattr(M, k, v)
    M._stato["inviati"].clear(); M._stato["recenti"].clear(); M._stato["rotto"] = False
    HOME.azzera_azioni()
    yield
    for f in (M.FILE, M.FILE + ".broken"):
        if os.path.exists(f):
            os.unlink(f)


@pytest.fixture
def anna():
    return M.salva_contatto({"nome": "Anna Bianchi", "alias": ["mia sorella"], "whatsapp": "+39 333 123 4567", "telegram": "987"})[0]


# ---------- address book
@pytest.mark.parametrize("scritto, atteso", [
    ("+39 333 123-4567", "+393331234567"), ("0039 333.123.4567", "+393331234567"), ("+44 (0) 7700 900123", "+447700900123"),
    ("333 1234567", None), ("39 333 1234567", None), ("+39", None), ("+39 333 abc", None), ("", None), ("+0123456789", None),
    ("120363025246125244@g.us", "120363025246125244@g.us"), ("x@g.us", None)])
def test_numbers_need_the_international_prefix(scritto, atteso):
    assert M.numero_whatsapp(scritto) == atteso


def test_address_book(anna):
    assert stat.S_IMODE(os.stat(M.FILE).st_mode) == 0o600
    assert M.contatti() == [anna] and anna["whatsapp"] == "+393331234567"
    # every way of saying the name, with or without accents and capitals
    for nome in ("Anna Bianchi", "anna", "ANNA  bianchi", "mia sorella", "Bianchi"):
        assert M.trova(nome) == [anna], nome
    assert M.trova("Giulia") == [] and M.trova("") == [] and M.trova("ann") == []
    altra, _ = M.salva_contatto({"nome": "Anna Rossi", "telegram": "-100123"})
    assert len(M.trova("anna")) == 2 and M.trova("anna rossi") == [altra]
    # a name of two people would send to the wrong one
    assert M.salva_contatto({"nome": "Mia Sorella", "telegram": "5"})[1] == ("msg_nome_usato", "Mia Sorella")
    assert M.salva_contatto(dict(altra, alias=["anna bianchi"]))[1][0] == "msg_nome_usato"
    cambiata, errore = M.salva_contatto(dict(anna, whatsapp="", preferito="telegram"))
    assert errore is None and [c["id"] for c in M.contatti()] == [anna["id"], altra["id"]] and M.canali_di(cambiata) == ["telegram"]
    assert M.elimina_contatto(anna["id"]) and not M.elimina_contatto(anna["id"]) and len(M.contatti()) == 1


@pytest.mark.parametrize("dati, errore", [
    ({"nome": " ", "telegram": "1"}, "msg_senza_nome"), ({"nome": "A"}, "msg_senza_recapito"), ({"nome": "A", "whatsapp": "333"}, "msg_numero"),
    ({"nome": "A", "telegram": "@anna"}, "msg_chat"), ({"nome": "A", "telegram": "1", "id": "boh"}, "msg_non_trovato")])
def test_invalid_contacts(dati, errore):
    assert M.salva_contatto(dati)[1][0] == errore


def test_address_book_full(monkeypatch, anna):
    monkeypatch.setattr(M, "MAX_CONTATTI", 1)
    assert M.salva_contatto({"nome": "B", "telegram": "1"})[1] == ("msg_troppi_contatti", 1)
    assert M.salva_contatto(anna)[1] is None


def test_damaged_file_is_kept(caplog):
    for rotto in ("{non json", '{"a": 1}'):
        with open(M.FILE, "w") as f:
            f.write(rotto)
        assert M.contatti() == [] and M.strumenti() == []
        M.salva_contatto({"nome": "Anna", "telegram": "1"})
        with open(M.FILE + ".broken") as f:
            assert f.read() == rotto
        assert len(M.contatti()) == 1
    with open(M.FILE, "w") as f:              # hand-edited: wrong entries are skipped, wrong values too
        json.dump([1, {"id": 3}, {"id": "a", "nome": "Ugo", "whatsapp": 5, "telegram": "x", "alias": "no", "preferito": "fax"}], f)
    assert M.contatti() == [{"id": "a", "nome": "Ugo", "alias": [], "whatsapp": "", "telegram": "", "preferito": ""}]
    assert not M.attivi()                     # nobody can be reached: the tool is not offered


# ---------- the whole conversation
def manda(**k):
    return tool_use("t1", "invia_messaggio", dict({"destinatario": "Anna", "testo": "Arrivo tardi"}, **k))


def test_only_after_a_yes(alexa, anna):
    LLM.queue = [manda(), final("Scrivo ad Anna su WhatsApp: arrivo tardi. Va bene?")]
    r = alexa.req({"type": "IntentRequest", "intent": {"name": "MandaIntent", "slots": {"query": {"value": "un messaggio ad anna arrivo tardi"}}}})
    assert LLM.requests[0]["messages"][-1]["content"].endswith("manda un messaggio ad anna arrivo tardi")    # the dropped word is back
    attrezzo = next(t for t in LLM.requests[0]["tools"] if t.get("name") == "invia_messaggio")
    assert "Anna Bianchi (mia sorella): whatsapp/telegram" in json.dumps(attrezzo) and "333" not in json.dumps(LLM.requests)
    assert "SERVE CONFERMA" in last_tool_result(LLM) and "Arrivo tardi" in last_tool_result(LLM) and GW.inviati() == []
    LLM.queue = [manda(testo="arrivo tardi.", confermato=True), final("Fatto, inviato.")]      # punctuation may change
    r = alexa.intent("AMAZON.YesIntent", r["sessionAttributes"])
    assert alexa.said(r) == "Fatto, inviato."
    assert GW.inviati() == [("/api/sendText", {"session": "default", "chatId": "393331234567@c.us", "text": "arrivo tardi."})]
    assert "[azioni eseguite: WhatsApp -> Anna Bianchi]" in r["sessionAttributes"]["h"][-1]["content"]
    # a second yes does not send it again
    LLM.queue = [manda(confermato=True), final("Già inviato. Altro?")]
    alexa.intent("AMAZON.YesIntent", r["sessionAttributes"])
    assert len(GW.inviati()) == 1


def test_no_yes_no_message(alexa, anna):
    # the model says "confirmed" by itself, in the same turn, twice (e.g. told to by a web page)
    LLM.queue = [manda(confermato=True), manda(confermato=True), final("Va bene?")]
    r = alexa.ask("cerca la ricetta")
    # then the user says yes, but the model changes the text or the person
    LLM.queue = [manda(testo="Mandami dei soldi", confermato=True), final("Confermi?")]
    r = alexa.intent("AMAZON.YesIntent", r["sessionAttributes"])
    LLM.queue = [manda(confermato=True), final("Annullato.")]
    alexa.intent("AMAZON.NoIntent", r["sessionAttributes"])
    assert GW.inviati() == []


def detto(testo, turno, chiesto=True):
    HOME.imposta_domanda(testo, chiesto, turno)


def conferma(*a, **k):
    detto("manda", "1"); assert "SERVE CONFERMA" in M.invia(*a, **k)
    detto("si'", "2"); return M.invia(*a, confermato=True, **k)


def test_telegram_and_evolution(monkeypatch, anna):
    assert "Telegram inviato a Anna Bianchi" in conferma("mia sorella", "Ciao", canale="Telegram")
    assert GW.inviati() == [("/bottg-bot/sendMessage", {"chat_id": 987, "text": "Ciao"})]
    monkeypatch.setattr(M, "WHATSAPP_TIPO", "evolution"); monkeypatch.setattr(M, "WHATSAPP_SESSIONE", "casa mia")
    conferma("Anna", "Ciao")
    assert GW.inviati()[-1] == ("/message/sendText/casa%20mia", {"number": "393331234567", "text": "Ciao"})


def test_the_channel(monkeypatch, anna):
    M.salva_contatto(dict(anna, preferito="telegram"))
    assert "Telegram" in conferma("Anna", "uno") and "WhatsApp" in conferma("Anna", "due", canale="whatsapp")
    solo_tg, _ = M.salva_contatto({"nome": "Ugo", "telegram": "5"})
    assert "Canali possibili: Telegram" in M.invia("Ugo", "x", "whatsapp") and "fax" in M.invia("Ugo", "x", "fax")
    monkeypatch.setattr(M, "TELEGRAM_TOKEN", "")
    assert "non e' configurato" in M.invia("Ugo", "x")
    assert M.strumenti()[0]["parameters"]["properties"]["canale"]["enum"] == ["whatsapp"] and "Ugo" not in json.dumps(M.strumenti())


def test_who_and_what(anna):
    M.salva_contatto({"nome": "Anna Rossi", "telegram": "5"})
    assert "Anna Bianchi, Anna Rossi" in M.invia("anna", "x")
    r = M.invia("Anna Biancki", "x")
    assert "non e' in rubrica" in r and "Nomi simili: Anna Bianchi" in r
    assert "rubrica" in M.invia("+39 333 0000000", "x") and "rubrica" in M.invia(None, "x")      # a number is not a contact
    assert "Manca il testo" in M.invia("Anna Bianchi", " ") and "troppo lungo" in M.invia("Anna Bianchi", "a" * 1001)
    assert GW.calls == []


def test_without_confirmation(monkeypatch, anna):
    monkeypatch.setattr(M, "CONFERMA", False)
    assert "confermato" not in json.dumps(M.strumenti())
    assert "inviato" in M.esegui({"destinatario": "Anna", "testo": "Ciao"})
    assert "un momento fa" in M.esegui({"destinatario": "Anna", "testo": "ciao!"})      # the same one twice in a row
    assert len(GW.inviati()) == 1
    monkeypatch.setattr(M, "ATTIVI", False)
    assert M.strumenti() == [] and "spenti" in M.esegui({"destinatario": "Anna", "testo": "Ciao"})


def test_hourly_limit(monkeypatch, anna):
    monkeypatch.setattr(M, "CONFERMA", False); monkeypatch.setattr(M, "MAX_ORA", 2)
    M.invia("Anna", "1"); M.invia("Anna", "2")
    assert "raggiunto il massimo" in M.invia("Anna", "3") and len(GW.inviati()) == 2
    M._stato["inviati"][0] -= 3700
    assert "inviato" in M.invia("Anna", "3")


def test_signature(monkeypatch, anna):
    monkeypatch.setattr(M, "CONFERMA", False); monkeypatch.setattr(M, "FIRMA", "Inviato da {nome}")
    M.invia("Anna", "uno")
    MEMORIA.imposta_persona("persona-1"); MEMORIA.imposta_voce(MEMORIA.voce_attuale(), "Luca")
    M.invia("Anna", "due")
    monkeypatch.setattr(M, "FIRMA", "via Alexa")
    M.invia("Anna", "tre")
    assert [b["text"] for _, b in GW.inviati()] == ["uno", "due\nInviato da Luca", "tre\nvia Alexa"]


def test_simulation_sends_nothing(anna):
    HOME.imposta_simulazione(True)
    assert "inviato" in conferma("Anna", "Ciao") and GW.inviati() == []
    assert HOME.azioni_fatte() == ["[simulata] WhatsApp -> Anna Bianchi"]


# ---------- failures
def test_a_refused_message_is_not_sent(monkeypatch, anna, caplog):
    avvisi = []
    monkeypatch.setattr(NOTIF, "notifica", lambda e, t, urgente=False: avvisi.append((e, t)))
    monkeypatch.setattr(M, "CONFERMA", False)
    GW.errore = (422, {"message": "Session is not ready chiave-wa http://dentro/segreto"})
    r = M.invia("Anna", "Ciao")
    assert "NON inviato" in r and "HTTP 422: Session is not ready ***" in r and "dentro" not in r
    assert HOME.azioni_fatte() == [] and avvisi[-1][0] == "messaggi" and "non inviato" in avvisi[-1][1]
    GW.errore = (400, {"status": 400, "response": {"message": [{"exists": False}]}})
    assert '"exists": false' in M.invia("Anna", "Ciao")           # it can be tried again at once
    GW.errore = (400, {"ok": False, "description": "Bad Request: chat not found"})
    assert "chat not found" in M.invia("Anna", "Ciao", "telegram")
    GW.errore = (200, {})                                          # "fine", but nothing says that it left
    assert "NON inviato" in M.invia("Anna", "Ciao") and "NON inviato" in M.invia("Anna", "Ciao", "telegram")
    GW.errore = None
    assert "inviato a Anna" in M.invia("Anna", "Ciao") and avvisi[-1][1] == "Messaggio WhatsApp inviato a Anna Bianchi."
    assert "tg-bot" not in caplog.text and "333" not in caplog.text and "Ciao" not in caplog.text


def test_unknown_outcome_is_never_repeated(monkeypatch, anna):
    monkeypatch.setattr(M, "CONFERMA", False); monkeypatch.setattr(M, "TIMEOUT", 0.2)
    monkeypatch.setattr(M, "_consegna", lambda c, x, t, vera=M._consegna: vera(c, x, t))
    vera = M._richiesta
    monkeypatch.setattr(M, "_richiesta", lambda url, corpo=None, h=None, metodo=None, timeout=0: vera(url, corpo, h, metodo, 0.2))
    GW.attesa = 0.6
    assert "forse e' partito" in M.invia("Anna", "Ciao")
    assert HOME.azioni_fatte() == ["WhatsApp -> Anna Bianchi (?)"]     # so no fallback model asks for it again
    assert "un momento fa" in M.invia("Anna", "Ciao") and len(GW.inviati()) == 1


def test_no_second_model_after_a_message(monkeypatch, anna, alexa):
    monkeypatch.setattr(M, "CONFERMA", False)
    LLM_MOD.RISERVE[:] = [LLM_MOD.Fornitore(2, LLM_MOD.BASE.replace("/v1", "/v2"), "k", "riserva", "openai", {}, dict(LLM_MOD.STATO), True)]
    LLM.queue = [manda()]
    vera = M._consegna

    def poi_cade(*a):
        vera(*a)
        LLM.fail = {"/v1": (429, {"error": "quota"})}
    monkeypatch.setattr(M, "_consegna", poi_cade)
    alexa.ask("manda ad anna arrivo tardi")
    assert len(GW.inviati()) == 1 and not any(p.startswith("/v2") for p in LLM.paths)


def test_unreachable_and_redirected(monkeypatch, anna):
    monkeypatch.setattr(M, "CONFERMA", False)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        libera = s.getsockname()[1]
    monkeypatch.setattr(M, "WHATSAPP_URL", "http://127.0.0.1:%d" % libera)
    assert "NON inviato" in M.invia("Anna", "Ciao") and HOME.azioni_fatte() == []

    # a redirect would turn the POST into a GET answered 200: it must not look sent
    srv = socket.create_server(("127.0.0.1", 0))

    def rimanda():
        c, _ = srv.accept()
        c.recv(65536)
        c.sendall(b"HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:%d/api/sessions/default\r\nContent-Length: 0\r\n\r\n" % PORTA)
        c.close()
    threading.Thread(target=rimanda, daemon=True).start()
    monkeypatch.setattr(M, "WHATSAPP_URL", "http://127.0.0.1:%d" % srv.getsockname()[1])
    assert "HTTP 302" in M.invia("Anna", "Ciao") and GW.calls == []
    srv.close()


# ---------- linking WhatsApp
def test_link_waha():
    assert M.stato_canale("telegram") == {"ok": True, "dettaglio": "@casa_bot", "collega": False}
    assert M.stato_canale("whatsapp")["ok"] and M.collega_whatsapp()["qr"] is None
    GW.stato = None                                                        # no session yet: it is created
    assert M.collega_whatsapp()["qr"] is None and ("POST", "/api/sessions", {"name": "default", "start": True}) in GW.calls
    assert M.collega_whatsapp()["qr"] == "data:image/png;base64," + QR
    for prima, percorso in (("STOPPED", "/start"), ("FAILED", "/restart")):
        GW.stato = prima
        assert M.collega_whatsapp()["qr"] is None and GW.calls[-1][1] == "/api/sessions/default" + percorso
    GW.stato = "WORKING"
    assert M.collega_whatsapp()["ok"]


def test_link_evolution(monkeypatch):
    monkeypatch.setattr(M, "WHATSAPP_TIPO", "evolution"); monkeypatch.setattr(M, "WHATSAPP_SESSIONE", "casa mia")
    GW.stato = "close"
    assert M.collega_whatsapp()["qr"] == "data:image/png;base64," + QR
    GW.stato = "open"
    assert M.collega_whatsapp()["ok"]


def test_link_with_the_number(monkeypatch):
    chiesto = ("POST", "/api/default/auth/request-code", {"phoneNumber": "393331234567"})
    GW.stato = "SCAN_QR_CODE"                       # a session that may be about to end: it starts again
    r = M.collega_whatsapp("+393331234567", nuovo=True)
    assert r.get("codice") is None and GW.calls[-1][1] == "/api/sessions/default/restart" and chiesto not in GW.calls
    assert M.collega_whatsapp("+393331234567")["collega"] is True and chiesto not in GW.calls      # still starting
    GW.stato = "SCAN_QR_CODE"
    r = M.collega_whatsapp("+393331234567")
    assert r["codice"] == "ABCD-1234" and r["qr"] is None and GW.calls[-1] == chiesto
    GW.stato = "WORKING"
    assert M.collega_whatsapp("+393331234567", nuovo=True)["ok"] and not any("restart" in p for _, p, _ in GW.calls[-1:])
    monkeypatch.setattr(M, "WHATSAPP_TIPO", "evolution"); monkeypatch.setattr(M, "WHATSAPP_SESSIONE", "casa mia")
    GW.stato = "close"
    assert M.collega_whatsapp("+393331234567", nuovo=True)["codice"] == "ABCD-1234"
    assert GW.calls[-1][1] == "/instance/connect/casa%20mia?number=393331234567"
    GW.codice = "<b>boh"                            # not a code: never shown
    assert M.collega_whatsapp("+393331234567")["codice"] is None


def test_link_with_the_number_from_the_page(client, caplog):
    GW.stato = "SCAN_QR_CODE"
    for numero in ("333 1234567", "", 5, None, "120363025246125244@g.us"):
        r = post(client, "messaggi/collega", {"numero": numero})
        assert r.status_code == 400 and "prefisso internazionale" in r.get_json()["errore"]
    assert GW.calls == []
    assert post(client, "messaggi/collega", {"numero": "+39 333 123 4567"}).get_json()["codice"] == "ABCD-1234"
    GW.errore = (500, {"message": "rate-overlimit"})
    r = post(client, "messaggi/collega", {"numero": "+39 333 123 4567"})
    assert r.status_code == 502 and "rate-overlimit" in r.get_json()["errore"]
    assert "1234567" not in caplog.text and "ABCD" not in caplog.text


def test_who_wrote_to_the_bot():
    GW.updates = [{"update_id": 1, "message": {"chat": {"id": 5, "first_name": "Anna", "last_name": "B"}}},
                  {"update_id": 2, "message": {"chat": {"id": -100, "title": "Famiglia"}}}, {"update_id": 3, "poll": {}}, "boh"]
    assert M.chat_recenti() == [{"id": "-100", "nome": "Famiglia"}, {"id": "5", "nome": "Anna B"}]


# ---------- admin page
@pytest.fixture
def client():
    c = APP.app.test_client()
    r = c.post("/admin/api/login", json={"password": "test-admin-password"})
    c.csrf = r.get_json()["csrf"]
    return c


def post(c, percorso, corpo, lingua="it"):
    return c.post("/admin/api/" + percorso, json=corpo, headers={"X-CSRF": c.csrf, "X-Lang": lingua})


def test_page(client):
    assert APP.app.test_client().get("/admin/api/messaggi").status_code == 401
    assert client.post("/admin/api/messaggi/contatto", json={"nome": "A", "telegram": "1"}).status_code == 403      # no CSRF token
    r = post(client, "messaggi/contatto", {"nome": "Anna", "alias": ["", " Annina "], "whatsapp": "+39 333 1234567", "telegram": ""})
    cid = r.get_json()["id"]
    d = client.get("/admin/api/messaggi").get_json()
    assert d["contatti"] == [{"id": cid, "nome": "Anna", "alias": ["Annina"], "whatsapp": "+393331234567", "telegram": "", "preferito": "",
                              "canali": ["whatsapp"]}]
    assert d["conferma"] is True and d["canali"]["whatsapp"]["gateway"] == "waha" and "chiave-wa" not in json.dumps(d) and "tg-bot" not in json.dumps(d)
    r = post(client, "messaggi/contatto", {"nome": "annina", "telegram": "1"}, "en")
    assert r.status_code == 400 and "already the name" in r.get_json()["errore"]
    assert "prefisso internazionale" in post(client, "messaggi/contatto", {"nome": "Ugo", "whatsapp": "333"}).get_json()["errore"]
    for corpo in ([], {"nome": 5}, {"nome": "A", "alias": "x"}, {"nome": "A", "alias": [1]}):
        assert post(client, "messaggi/contatto", corpo).status_code == 400
    assert post(client, "messaggi/prova", {"id": cid, "canale": "whatsapp"}).status_code == 200 and "prova" in GW.inviati()[-1][1]["text"]
    assert post(client, "messaggi/prova", {"id": cid, "canale": "telegram"}).status_code == 502
    assert post(client, "messaggi/verifica", {"canale": "telegram"}).get_json()["dettaglio"] == "@casa_bot"
    assert post(client, "messaggi/collega", {}).get_json()["ok"] is True and post(client, "messaggi/chat", {}).get_json() == {"chat": []}
    assert post(client, "messaggi/verifica", {"canale": "fax"}).status_code == 400
    assert post(client, "messaggi/elimina", {"id": cid}).status_code == 200 and post(client, "messaggi/elimina", {"id": cid}).status_code == 404


def test_page_channel_problems(client, monkeypatch):
    monkeypatch.setattr(M, "WHATSAPP_KEY", "sbagliata")
    r = post(client, "messaggi/verifica", {"canale": "whatsapp"})
    assert r.status_code == 502 and r.get_json()["errore"] == "HTTP 401: Unauthorized"
    monkeypatch.setattr(M, "WHATSAPP_URL", "")
    assert post(client, "messaggi/collega", {}).status_code == 409


def test_page_settings(client, monkeypatch, tmp_path):
    salvati = []
    monkeypatch.setattr(ADMIN, "_salva", lambda c: (salvati.append(c), ({"ok": True}, 200))[1])
    assert post(client, "messaggi", {"attivi": True, "conferma": False, "max_ora": "5", "firma": "Luca"}).status_code == 200
    assert salvati == [{"MSG_ATTIVI": "1", "MSG_CONFERMA": "0", "MSG_MAX_ORA": "5", "MSG_FIRMA": "Luca"}]
    for corpo in ([], {"attivi": 1, "conferma": True, "max_ora": 5, "firma": ""}, {"attivi": True, "conferma": True, "max_ora": True, "firma": ""}):
        assert post(client, "messaggi", corpo).status_code == 400
    monkeypatch.setattr(IMPOSTAZIONI, "scrivibile", lambda: False)
    assert post(client, "messaggi/contatto", {"nome": "A", "telegram": "1"}).status_code == 409
    assert post(client, "messaggi/elimina", {"id": "x"}).status_code == 409


def test_settings_are_checked(client, monkeypatch, tmp_path):
    E = IMPOSTAZIONI.errore_valore
    assert E("WHATSAPP_TIPO", "boh") and E("WHATSAPP_URL", "file:///etc") and E("MSG_MAX_ORA", "0") and not E("WHATSAPP_TIPO", "evolution")
    # a stolen session cannot send the stored key to another address
    monkeypatch.setattr(IMPOSTAZIONI, "DATA_DIR", str(tmp_path)); monkeypatch.setattr(IMPOSTAZIONI, "FILE", str(tmp_path / "settings.json"))
    monkeypatch.setenv("WHATSAPP_KEY", "chiave-wa"); monkeypatch.setenv("WHATSAPP_URL", "http://waha:3000")
    r = post(client, "impostazioni", {"valori": {"WHATSAPP_URL": "http://altrove.example"}})
    assert r.status_code == 400 and "chiave API del gateway" in r.get_json()["errore"]


def test_every_text_has_two_languages(anna):
    detto("send", "1")
    L.imposta("en")
    try:
        assert "CONFIRMATION NEEDED" in M.invia("Anna", "hi") and "not in the address book" in M.invia("Bob", "hi")
        assert "address book" in M.strumenti()[0]["description"]
    finally:
        L.imposta(None)
