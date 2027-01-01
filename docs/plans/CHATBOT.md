# TikTok-Chatbot — Beta-Status, Architektur & offene Punkte

> **Status: Beta (umgesetzt, aber bewusst mit Einschränkungen).** Die
> Nutzer-Doku steht in `docs/GUIDE.md` (*TikTok Chatbot*); dieses Dokument
> beschreibt den aktuellen Implementierungsstand, die Entscheidungen dahinter,
> Sicherheits-/Risiko-Abwägungen und die **offenen Punkte** der Beta.
> Stand: Januar 2027.

---

## 1. Überblick & aktueller Stand

Der Chatbot postet **automatisch Nachrichten im TikTok-Live-Chat** — z. B.
Dank an Viewer für Gifts/Follows oder Antworten auf Keyword-Befehle
(„!discord" → Link). Konfiguriert wird er vollständig im **Chatbot-Tab** des
Dashboards; die Konfiguration liegt in einer eigenen Datei
`config/chatbot.yaml`, die `sessionid` verschlüsselt in
`data/chatbot_session.json`.

**Wichtig:** Events *lesen* (Comments, Gifts, Likes …) funktioniert ohne Login.
Der Chatbot betrifft nur das **Schreiben** von Chat-Nachrichten und benötigt
daher eine eingeloggte TikTok-Session.

Umgesetzt und aktiv nutzbar:

| Bereich | Dateien |
|---|---|
| Bot-Logik, Reply-Regeln, Spam-Protection | `src/core/tiktok_chatbot.py` |
| Verschlüsselter Session-Store & Cookie-Extraktion | `src/core/chatbot_session.py`, `src/core/secure_storage.py` |
| Bridge-Wiring (Client-Bindung, Worker, Reload-Signal) | `src/python/main.py` |
| Status-Tracker (SSE + REST) | `src/core/api/chatbot_status.py` |
| REST-Routen & Pydantic-Modelle | `src/core/api/routes/chatbot.py`, `src/core/api/models.py` |
| GUI-Tab inkl. Beta-Dialog & Webview-Login | `templates/gui/chatbot-editor.js`, `templates/gui/index.html`, `src/python/gui.py` |
| Tests | `tests/test_core/test_tiktok_chatbot.py`, `tests/test_core/test_chatbot_session.py`, `tests/test_api/test_chatbot_routes.py`, `templates/gui/tests/chatbot-editor.test.js` |

---

## 2. Technische Grundlagen

| Aspekt | Detail |
|---|---|
| Library | `TikTokLive==6.6.6` (gepinnt in `requirements.txt`) |
| Senden | `await client.send_room_chat(content)` (seit 6.x) |
| Login | `client.web.set_session(session_id, tt_target_idc)` setzt die Cookies `sessionid` + `sessionid_ss` auf `.tiktok.com` |
| Room-ID | Wird beim Verbinden automatisch geholt — **nicht manuell nötig** |
| Signierung | Läuft über Euler Stream (kostenlose Community-Stufe) — vom Login unabhängig |
| Ausführungsort | Eigene Kernlogik im **Bridge-Prozess**, mit direktem Client-Zugriff; Event-Anbindung über den In-Process-`event_bus` |

Der TikTok-Client läuft auf einem eigenen Event-Loop-Thread (`main.run_bot`).
Alle Sends werden per `asyncio.run_coroutine_threadsafe()` auf diesen Loop
geplant (10 s Timeout), damit die HTTP-Session loop-konsistent bleibt.

---

## 3. Was der Bot zum Verbinden braucht

| Was | Wofür | Woher |
|---|---|---|
| `@username` des Streamers | Verbindung zum Live (Lesen) | TikTok-URL — bereits konfiguriert |
| `sessionid` (Cookie) | Identität des Accounts, als der gepostet wird | Webview-Login oder manuelle Eingabe (§4) |
| `tt-target-idc` *(optional)* | TikTok-Rechenzentrum (z. B. `va`, `maliva`, `useast2a`, `eu-ttp2`) | Steht in denselben Cookies; falscher Wert = Auth-Fehler |
| Room-ID | ❌ nicht nötig | Holt die Library selbst |
| Euler-API-Key | ❌ nicht nötig | Nur für höhere Rate-Limits beim Lesen relevant |

---

## 4. Login-Varianten (beide umgesetzt)

### Variante A — Manuelle Session-Eingabe

1. Auf **tiktok.com** mit dem Account einloggen, der im Chat schreiben soll.
2. **F12** → *Application* (Chrome/Edge) bzw. *Speicher* (Firefox) →
   **Cookies → https://www.tiktok.com**.
3. Wert von **`sessionid`** kopieren (optional **`tt-target-idc`** notieren).
4. Im Chatbot-Tab einfügen und speichern; *„How do I get the session ID?"*
   zeigt dieselben Schritte im GUI.

**Vorteil:** Keine Extra-Abhängigkeiten. **Nachteil:** Für Nicht-Techniker
ungewohnt; Fehleranfällig (falsches Feld, abgelaufene Session).

### Variante B — Eingebetteter Webview-Login (Desktop-App)

**„Mit TikTok anmelden"** im Chatbot-Tab öffnet ein pywebview-Fenster
(`src/python/gui.py`, `pywebview==6.2.1`, PyQt6-Backend) auf
`https://www.tiktok.com/login`. Ein Worker-Thread pollt
`Window.get_cookies()` (1 s Intervall, Timeout 5 min) und extrahiert
`sessionid` + `tt-target-idc` via
`core.chatbot_session.extract_session_cookies()`. Bei Erfolg werden die
Credentials verschlüsselt gespeichert und das `reload_chatbot`-Runtime-Signal
gesetzt; das Dashboard pollt `get_tiktok_login_state()` und zeigt
Badge/Toast. Ohne Desktop-App (reines Browser-Dashboard) bleibt der Button
ausgeblendet — Variante A ist der Fallback.

**Vorteil:** Komfortabelste UX, kein Cookie-Kopieren, kein Fremdserver.
**Nachteil:** Abhängig davon, dass der TikTok-Login-Flow im Webview funktioniert.

Die Bridge liest die Session vor jedem Connect
(`TikTokChatbot.apply_session_to_client()`) und ruft `client.web.set_session()`
auf; ein fehlgeschlagener Apply blockiert den Lesepfad **nicht**.

---

## 5. Architektur-Entscheidung: Nativ im Kernmodul

Der Chatbot ist **Produktfunktionalität**, kein Nutzer-Hook und kein Plugin:
ein eigenes Kernmodul `src/core/tiktok_chatbot.py` plus dünne Verdrahtung in
`src/python/main.py` (nach dem Muster von `port_scanner` /
`trigger_engine`). Damit sind pyright-Prüfung, ruff-Formatierung und
direkte Unit-Tests ohne Loader-Simulation möglich.

Der Bot abonniert `tiktok.gift`, `tiktok.follow`, `tiktok.join` und
`tiktok.comment` auf dem `event_bus` **nebenläufig zur TriggerEngine** — ohne
Queue-Kopplung, ohne Erweiterung der HookAPI und ohne dass Nutzer
`actions.mca`-Zeilen pflegen müssen. Deaktivierung ist der Master-Schalter
`enabled` in `config/chatbot.yaml` (Default: `false`).

---

## 6. Konfiguration (`config/chatbot.yaml`)

Eigene Datei über `core.paths.get_chatbot_config_file()` — GUI-Saves fassen
**nie** die globale `config.yaml` an. Fehlt die Datei oder ist sie ungültig,
gelten die Defaults (ungültige YAML meldet `CHATBOT-0002`).

```yaml
enabled: false
spam_protection:
  min_interval_s: 7.0     # Mindestpause zwischen zwei Sends
  max_per_minute: 8       # 60-Sekunden-Fenster
  max_queue: 20           # Queue-Cap; bei Flut werden Nachrichten verworfen
  dedupe_identical: true  # identische aufeinanderfolgende Texte verwerfen
  max_len: 150            # TikTok-Limit; längere Texte werden gekürzt
replies:
  - {on: gift,    match: "",       message: "Danke {user} für {gift}! 💖"}
  - {on: follow,  match: "",       message: "Danke fürs Folgen, {user}!"}
  - {on: keyword, match: "discord", message: "Komm auf unseren Discord, {user}!"}
session:
  tt_target_idc: ""       # optionaler IDC-Hint; sessionid NIE hier ablegen!
```

- **`replies`**: `on` ∈ `gift | follow | join | keyword`. Die **erste
  passende Regel gewinnt** — ein Event löst nie zwei Posts aus. Bei `gift`
  ist `match` der exakte Gift-Name (kleingeschrieben, leer = jedes Gift);
  bei `keyword` trifft der Wortanfang (case-insensitive, `comment == keyword`
  oder beginnt mit `keyword + " "`). Ungültige Regeln werden verworfen;
  ohne `replies`-Liste gelten die Gift-/Follow-Defaults.
- **Platzhalter:** `{user}`, `{gift}`, `{comment}`; unbekannte Platzhalter
  bleiben unverändert sichtbar (`_SafeMap`).
- **Rate-Limiter:** Fenster-Limit → Dedupe → Mindestabstand → Send.
  Drops erhöhen `dropped_count`, sind aber sonst still (Flutschutz ist
  Normalbetrieb).
- **Auto-Disable:** Nach 3 aufeinanderfolgenden Sendefehlern wird der Bot
  gestoppt und `CHATBOT-0003` gemeldet; ein erneutes Aktivieren über die
  Config setzt den Zähler zurück.
- **Hot-Reload:** GUI/API schreiben die YAML und legen das Runtime-Signal
  `reload_chatbot` ab; der `_reload_signal_watcher` der Bridge ruft
  `reload_config()` auf — kein Neustart nötig.

---

## 7. API, Status & GUI

**REST (`/api/v1/chatbot/…`, Router `routes/chatbot.py`):**

| Methode | Pfad | Zweck |
|---|---|---|
| GET / PUT | `/config` | `chatbot.yaml` lesen bzw. ersetzen (PUT setzt Reload-Signal) |
| GET / PUT / DELETE | `/session` | Session-Info (maskiert) / Credentials speichern / löschen |
| GET | `/status` | Letzter Status-Snapshot der Bridge (`null` wenn veraltet) |

`ChatbotStatusTracker` (`src/core/api/chatbot_status.py`) speichert den
letzten `chatbot.status`-Event (via `POST /api/v1/events`) im Speicher und
behandelt ihn nach **90 s** ohne Bridge-Update als veraltet (`null`). Der
Snapshot enthält `enabled`, `active`, `auto_disabled`, `connected`,
`has_session`, `sent_count`, `dropped_count`, `queue_size`, `last_error`.
Realtime-Updates laufen über SSE (`/api/v1/events/stream`).

**GUI (`templates/gui/chatbot-editor.js`):**

- Beim ersten Öffnen erscheint der **Beta-Warn-Dialog** (ToS-Grauzone,
  Bann-Risiko, Bot-Account); Bestätigung wird in `localStorage`
  (`tiktok2mc_chatbot_beta_ack`) gemerkt.
- Master-Toggle, Regel-Editor, Spam-Protection-Felder, Session-Karte
  (manuell / Webview-Login / „Session abgelaufen"-Hinweis), Status-Pill
  und Fehlerbox; bei deaktiviertem Bot ein eigener Hinweis statt „inaktiv".

**Fehlercodes (`src/core/error_codes.py`, Subsystem `CHATBOT`):**

| Code | Bedeutung |
|---|---|
| `CHATBOT-0001` | Nachricht senden fehlgeschlagen |
| `CHATBOT-0002` | Config ungültig — Defaults werden verwendet |
| `CHATBOT-0003` | Bot nach wiederholten Sendefehlern automatisch deaktiviert |
| `CHATBOT-0004` | Session-Store-/Apply-Fehler |

---

## 8. Sicherheit

- Die `sessionid` ist **so wertvoll wie ein Passwort** — volle Kontoübernahme
  möglich.
- Speicherung ausschließlich verschlüsselt via `core/secure_storage.py`
  (Fernet, maschinenlokale Key-Datei) in `data/chatbot_session.json`.
- **Niemals** Klartext in `config.yaml`, `chatbot.yaml`, Logs, Error-Reports
  oder Screenshots. Die API liefert nur eine maskierte Vorschau
  (`abcd…wxyz`); der Rohwert verlässt die lokale Session-Karte nicht.
- Validierung: `session_id` 10–512 Zeichen (`[A-Za-z0-9_%-]`),
  `tt_target_idc` optional (`[A-Za-z0-9-]`, max. 64 Zeichen).
- Manuelles Kopieren: nur auf eigenen Geräten, Wert nie weitergeben.

---

## 9. Risiken & Grenzen (Beta)

| Risiko | Bewertung / Gegenmaßnahme |
|---|---|
| **Account-Ban** | Automatisierte Posts sind eine ToS-Grauzone. Mit ≥5 s Abstand und wenigen Nachrichten pro Stream vertretbar, Restrisiko bleibt. **Separaten Bot-Account verwenden, nie den Haupt-Account.** |
| **Chat-Rate-Limits** | TikTok limitiert Chat stark. Limiter + Queue-Drop statt endloser Warteschlange. |
| **Duplikat-Block** | TikTok verwirft identische aufeinanderfolgende Nachrichten → `dedupe_identical` (Default an). |
| **Session-Ablauf** | `sessionid` rotiert bei Sicherheitsereignissen/Logout; Browser-Login invalidiert sie. Aktuell nur indirekt über Sendefehler/`last_error` sichtbar (siehe offene Punkte). |
| **Anti-Bot-Detection** | TikTok erkennt Muster; keine Garantie für dauerhaften Betrieb. |

---

## 10. Offene Punkte

- [ ] **TikTokLive-Upgrade prüfen:** Aktuell ist `6.6.6` gepinnt. Neuere
      Versionen (7.x) enthalten einen Cookie-Domain-Fix für eingeloggte
      Sessions — vor einem Wechsel Lesepfad + Webview-Login gegen testen.
- [ ] **Session-Ablauf explizit diagnostizieren:** Derzeit führt eine
      abgelaufene `sessionid` zu Sendefehlern (`CHATBOT-0001`) und ggf.
      Auto-Disable (`CHATBOT-0003`). Eine klare „Session abgelaufen → erneut
      anmelden"-Meldung im Status/GUI fehlt noch.
- [ ] **Ban-Risiko final kommunizieren:** Der Beta-Dialog im Chatbot-Tab
      existiert; Text/Disclaimers und Hinweis auf den Bot-Account sollten
      vor der Beta-Breite noch final geprüft werden.

---

## 11. Einordnung

**TikFinity** nutzt einen Autorisierungs-Popup-Flow („Connect to TikTok LIVE"
→ „Authorize") und muss vor jedem Stream neu verbunden werden, hat aber
dieselben Chat-Rate-Limits. Der Webview-Login (§4) bildet diese UX lokal
nach — ohne Fremdserver, zusätzlich mit manuellem Fallback.

**Euler Stream:** Jede Verbindungsanfrage wird bereits über Eulers
Signatur-Server signiert (Community-Stufe). `eulerstream.com/websockets` ist
ein *zusätzlicher* Managed-Dienst (eigene WSS-Verbindung, bezahlt), der für
den lokalen Desktop-Anwendungsfall nicht nötig ist — höchstens für
Multi-Stream-/Server-Setups relevant.
