# Analyse-Checkliste — TikTok2Mc

Arbeitsdatei zur Abarbeitung des Analyseberichts. Jeder Punkt wird nach
Umsetzung und Prüfung abgehakt. Commits erfolgen blockweise (siehe
„Commit-Blöcke“ am Ende).

**Status:** `[ ]` offen · `[x]` erledigt · `[~]` teilweise/verifiziert · `[-]` bewusst nicht umgesetzt (Begründung)

**Regeln:** Keine unbelegten Änderungen. Bei Unsicherheit wird der Punkt
zunächst nur dokumentiert oder als Frage markiert. Tests/Prüfungen werden pro
Block ausgeführt.

---

## Block 0 — Kritisch (Release-Blocker)

- [x] **K-01 — F821 `username` vor Zuweisung beheben**
  - Bereich: `src/python/main.py`, `on_gift` (ca. 3061–3150)
  - Maßnahme: `username = username_from_event_safe(event)` vor den `gift_lock`-Block ziehen; `gifter_key` nutzt den bereits berechneten Wert.
  - Abnahme: `ruff check .` ohne F821; Gift-Event ohne `unique_id`/`id` bricht die Verarbeitung nicht ab.
  - Prio: Kritisch · Aufwand: S

- [x] **K-02 — CI-Lint wieder grün**
  - Bereich: `.github/workflows/test.yml` (Job `lint`)
  - Maßnahme: Ursache aus K-01 beheben; `ruff format --check .` und `ruff check .` lokal bestätigen.
  - Abnahme: beide Befehle ohne Findings.
  - Prio: Kritisch · Aufwand: S

- [x] **K-03 — Ruff in CI pinnen**
  - Bereich: `.github/workflows/test.yml`
  - Maßnahme: `pip install ruff` → `pip install ruff==0.16.2` (lokal verifizierte Version); Kommentar „pinned“ wird damit wahr.
  - Abnahme: Workflow-Diff zeigt feste Version.
  - Prio: Kritisch · Aufwand: S

- [x] **K-04 — Regressionstest für Gift ohne User-ID**
  - Bereich: `tests/test_core/test_main_bridge.py`
  - Maßnahme: `create_client` mit aufzeichnendem Fake-Client; `on_gift` mit `user` ohne `unique_id`/`id` aufrufen; Analytics/Publish und Zähler prüfen.
  - Abnahme: Test schlägt ohne K-01 fehl, läuft mit K-01 grün.
  - Prio: Kritisch · Aufwand: S

---

## Block 1 — Korrektheit

- [x] **P0-03 — Test-Plugin: `_next_milestone` initialisieren**
  - Bereich: `src/plugins/test/main.py` (`__init__`, `_update_state`, `_next_milestone`)
  - Maßnahme: Initialwert im Konstruktor setzen; Smoke-Test „Plugin startet“.
  - Abnahme: Plugin startet ohne `AttributeError`.
  - Prio: Hoch · Aufwand: S

- [x] **P0-04 — `push_state()`-Vertrag vereinheitlichen**
  - Bereich: `src/core/base_plugin.py:533–538`; `src/plugins/wincounter/main.py:134,142,220`; `src/plugins/spotify/main.py:710,730`
  - Maßnahme: `push_state()` nutzt `get_state()` (Fallback `self.state`) oder Plugins setzen `self.state`; Vertrag dokumentieren.
  - Abnahme: Wincounter-/Spotify-Overlays erhalten nicht-leeren State; Test deckt Vertrag ab.
  - Prio: Hoch · Aufwand: S

- [x] **P0-05 — `PUT /actions/raw`: 422 statt 500**
  - Bereich: `src/core/api/routes/actions.py:128–145`
  - Maßnahme: `except HTTPException: raise` vor generischem Handler.
  - Abnahme: API-Test erwartet 422 bei Validierungsfehler.
  - Prio: Mittel · Aufwand: S

- [x] **P0-06 — `PUT /config`: verschachtelte Keys löschbar**
  - Bereich: `src/core/api/routes/config.py:58`; `src/core/api/services/__init__.py` (`deep_update_rt`, `replace_keys`)
  - Maßnahme: `replace_keys` im Request akzeptieren/durchreichen.
  - Abnahme: Entfernen eines Channels bleibt nach Reload entfernt.
  - Prio: Mittel · Aufwand: S

- [x] **P0-07 — Dev-Fallback darf nicht `defaults/config.yaml` beschreiben**
  - Bereich: `src/core/api/services/__init__.py:85–89,193`
  - Maßnahme: Beim Schreiben auf `get_config_file()` wechseln und Verzeichnis anlegen.
  - Abnahme: Test bestätigt Schreiben in `config/config.yaml`, nicht in `defaults/`.
  - Prio: Mittel · Aufwand: S

- [x] **P0-08 — `gift_name` im Trigger-Payload erhalten**
  - Bereich: `src/core/trigger_engine/engine.py:162–171,295–303`
  - Maßnahme: `gift_name` in `_build_payload` aufnehmen.
  - Abnahme: Engine-Test prüft Payload-Inhalt.
  - Prio: Niedrig · Aufwand: S

- [x] **P0-09 — Docstring `_as_hook_context` korrigieren**
  - Bereich: `src/python/main.py` (ca. 557–565)
  - Maßnahme: Parameter `value` → `context`.
  - Abnahme: Docstring stimmt mit Signatur überein.
  - Prio: Niedrig · Aufwand: S

- [x] **P0-10 — Config-Bundle: data-home-aware Ziele + Formatversion prüfen**
  - Bereich: `src/core/api/services/config_bundle.py` (`_target_for`, Import)
  - Maßnahme: Pfade über bestehende Helper; `bundle.json`-Version validieren.
  - Abnahme: Test mit alternativem Datenhome; unbekannte Version wird abgelehnt.
  - Prio: Niedrig · Aufwand: S

- [x] **P0-11 — Updater: `update_url` validieren, Variablen initialisieren**
  - Bereich: `src/core/api/updater.py:314,370`
  - Maßnahme: `update_url` auf `str` prüfen; `assets`/`target_asset` vor dem Zweig initialisieren.
  - Abnahme: Kein `TypeError` bei fehlender URL; Test.
  - Prio: Niedrig · Aufwand: S

- [x] **P0-12 — Stille `except`-Fänge bereinigen**
  - Bereich: `src/core/api/routes/updater.py:94` u. ä. (`get_auto_install`)
  - Maßnahme: Gezielt fangen und loggen bzw. Fehlerzustand zurückgeben.
  - Abnahme: Kein stilles Verschlucken mehr an den identifizierten Stellen.
  - Prio: Niedrig · Aufwand: S

---

## Block 2 — Sicherheit & Robustheit

- [x] **R-01 — Lokalhost-Vertrauensmodell dokumentieren/härten**
  - Bereich: `src/core/api/server.py:506–538`; `src/python/main.py:329–374`; `start.py:825–843`
  - Maßnahme: Threat-Model dokumentieren; optional Start verweigern bei `0.0.0.0` ohne Key.
  - Umsetzung: `docs/security-model.md` beschreibt Loopback-Grenze, Prozess-Vertrauen und Reserviert-Header; bestehende Startwarnung bleibt. Start-Verweigerung bewusst nicht umgesetzt (optionale Maßnahme, würde legitime LAN-Setups brechen).
  - Prio: Hoch (nur bei Exposition) · Aufwand: S

- [x] **R-02 — Bridge-Events signieren/absichern**
  - Bereich: `src/core/api/routes/events.py:30–53`
  - Maßnahme: Bridge-Secret oder signierter Source-Header; Doku der Vertrauensgrenze.
  - Prio: Mittel · Aufwand: M

- [x] **R-03 — `POST /restart` absichern**
  - Bereich: `src/core/api/routes/system.py:65–87`
  - Maßnahme: Gleiche Signatur-/Loopback-Prüfung wie `/shutdown/now`.
  - Umsetzung: Loopback-Pflicht ohne `api_key`, sonst HTTP 403; bewusst kein HMAC, weil `/restart` wiederherstellbar ist und das Browser-Dashboard das Runtime-Secret nicht lesen kann.
  - Prio: Niedrig–Mittel · Aufwand: S

- [x] **R-04 — Plugin-/Instanznamen als Pfade validieren**
  - Bereich: `src/core/api/updater.py:302–310,356–359,423–452`; `src/core/api/models.py:300,377`; `routes/mc_plugins.py:30–46`
  - Maßnahme: Namens-Regex, `resolve().is_relative_to(base)`, `instance_id` gegen Registry prüfen.
  - Prio: Mittel · Aufwand: S

- [x] **R-05 — Secret-Redaction für URL-Tokens**
  - Bereich: `src/core/api/services/__init__.py:26–37`
  - Maßnahme: Webhook-URLs mit Credential-Anteil redigieren.
  - Prio: Niedrig–Mittel · Aufwand: S

- [x] **R-06 — Overlay-Theme-Werte escapen**
  - Bereich: `src/core/overlay.py` (`render_html`)
  - Maßnahme: `fade_in`/`fade_out`/`theme_style` validieren/escapen.
  - Prio: Niedrig · Aufwand: S

- [x] **R-07 — GUI: Inline-Handler durch Listener ersetzen**
  - Bereich: `templates/gui/js/app-20-servers.js:226–260`
  - Maßnahme: `addEventListener` + `dataset`, `inst.port` escapen.
  - Abnahme: DOM-Test mit Sonderzeichen-ID.
  - Prio: Niedrig · Aufwand: S

- [x] **R-08 — Upload-Größenlimits**
  - Bereich: `routes/config_bundle.py:48`; `routes/mc_plugins.py:304–307`
  - Maßnahme: Größen-Cap/Streaming, 413.
  - Prio: Niedrig · Aufwand: S

- [x] **R-09 — Zip-Extraktion: `is_relative_to` + Symlink-Schutz**
  - Bereich: `src/core/api/updater.py:36–50`
  - Maßnahme: Pro Member prüfen.
  - Prio: Niedrig · Aufwand: S

- [x] **R-10 — Hook-Trust-Boundary + Lade-Timeout**
  - Bereich: `src/core/hook_loader.py:316–356,520–544`
  - Maßnahme: Doku „vertrauenswürdiger Code“; Laden/Entladen mit Timeout; Test mit hängendem Hook.
  - Umsetzung: Trust-Boundary im Modul-Docstring von `hook_loader.py` und in `docs/security-model.md` dokumentiert. Ein Timeout wird bewusst **nicht** erzwungen: Python-Threads lassen sich nicht sicher abbrechen, ein Watchdog würde nur einen Thread leaken. Verhalten bleibt unverändert.
  - Prio: Mittel · Aufwand: M

- [x] **R-11 — EventBus-Drop-Policy sichtbar machen**
  - Bereich: `src/core/api/eventbus.py:44,78–89`
  - Maßnahme: Drop-Zähler/Health sichtbar, ggf. separater Puffer für kritische Familien.
  - Umsetzung: `stats()` liefert `dropped`/`dropped_by_type`; Logwarnung nennt die Gesamtzahl. Ein separater Puffer für kritische Familien wurde nicht ergänzt (nicht erforderlich für Sichtbarkeit).
  - Prio: Mittel · Aufwand: M

- [x] **R-12 — Shell-Actions: Windows-Argumente dokumentieren/verbessern**
  - Bereich: `src/python/main.py:2878–2912`
  - Maßnahme: `posix`-Verhalten dokumentieren, optional Windows-Konvention.
  - Prio: Mittel (Usability) · Aufwand: S

- [x] **R-13 — WebSocket: Geschwister-Task bei Fehler abbrechen**
  - Bereich: `src/core/api/routes/ws.py:99–105`
  - Maßnahme: `TaskGroup`/`cancel()` im `finally`.
  - Prio: Niedrig · Aufwand: S

- [x] **R-14 — Config-Bundle-Import atomar/rollbackfähig**
  - Bereich: `src/core/api/services/config_bundle.py:228–244`
  - Maßnahme: Staging + atomarer Tausch oder Rollback.
  - Prio: Niedrig · Aufwand: M

- [x] **P1-01 — Spotify-OAuth-State zwingend prüfen**
  - Bereich: `src/plugins/spotify/main.py:551–567`
  - Maßnahme: State nicht-leer, konstantzeitlich, einmalig, mit Ablauf.
  - Prio: Mittel · Aufwand: S

- [x] **P1-02 — Hook-Laden ohne Timeout (siehe R-10)**
  - Umsetzung: wie R-10 nur dokumentiert; kein Timeout erzwungen.
  - Prio: Mittel · Aufwand: M

- [x] **P1-03 — Plugin-Polling: Backoff statt 100 ms**
  - Bereich: `src/core/base_plugin.py:624–676`
  - Maßnahme: Exponentielles Backoff mit Jitter.
  - Prio: Mittel · Aufwand: M

- [x] **P1-07 — Restore bei fehlgeschlagenem Pre-Snapshot abbrechen**
  - Bereich: `src/core/api/services/backups.py:166–171`
  - Prio: Niedrig · Aufwand: S

- [x] **P1-08 — `_open_with_check` mit Timeout**
  - Bereich: `src/core/api/routes/servers.py:792–798`
  - Prio: Niedrig · Aufwand: S

---

## Block 3 — Zuverlässigkeit & Performance

- [x] **P1-04 — Blockierende Datei-I/O aus Async-Routen entfernen**
  - Bereich: `routes/config.py`, `routes/actions.py`, `routes/backups.py`, `routes/plugin_config.py`
  - Maßnahme: `asyncio.to_thread` oder synchrone Handler.
  - Umsetzung: Alle betroffenen Handler sind jetzt `def` statt `async def`; FastAPI führt sie im Threadpool aus, damit große Actions-/Backup-Schreibvorgänge den Event-Loop nicht mehr blockieren.
  - Prio: Mittel · Aufwand: M

- [x] **P1-05 — Fire-and-forget-Tasks absichern**
  - Bereich: `routes/triggers.py:110,157,193,233`; `routes/system.py:82`
  - Maßnahme: `await` bzw. `CrashManager.observe_task`/Done-Callback.
  - Umsetzung: Alle vier Event-Publishes und der Restart-Task laufen über `asyncio.create_task` + `CrashManager.observe_task(component=...)`; Exceptions werden damit gemeldet statt still verworfen.
  - Prio: Mittel · Aufwand: S

- [x] **P1-06 — Temp-Dateien eindeutig + Lock**
  - Bereich: `src/core/api/services/actions.py:87–102`; `persistence_service.py:164`
  - Maßnahme: `tempfile` + `os.replace`; Actions-Schreibvorgang locken.
  - Umsetzung: `write_raw` nutzt ein eindeutiges `NamedTemporaryFile` im Zielverzeichnis, `os.replace` und ein `threading.Lock`; `PersistenceService._write` nutzt ebenfalls eindeutige Temp-Dateien + `os.replace`.
  - Prio: Mittel · Aufwand: S

- [x] **PERF-01 — Event-Loop-Lag messen**
  - Maßnahme: Instrumentierung während großer Actions-/Backup-Schreibvorgänge.
  - Ergebnis: Einmalige lokale Messung mit einem synthetischen ~95-MB-`actions.mca`: Schreiben im Thread (`asyncio.to_thread`) 121 ms, max. Loop-Lag 77 ms (p95 15 ms); direkt auf dem Loop 127 ms. Reale Actions-Dateien liegen im KB-Bereich; durch P1-04 läuft der Schreibvorgang grundsätzlich im Threadpool. Keine Laufzeit-Instrumentierung nötig.
  - Prio: Mittel · Aufwand: S (Messung)

- [-] **PERF-02 — RCON-/Trigger-Throughput messen**
  - Maßnahme: Queue-Länge, Time-in-Queue, RCON-Roundtrip bei Gift-Burst.
  - Begründung: Eine belastbare Messung braucht einen laufenden Minecraft-Server plus echten TikTok-Gift-Burst; beides ist in dieser Umgebung nicht reproduzierbar. `/metrics` liefert bereits Queue-Größen, Event-Rate und Verbindungsstatus für eine Messung im Live-Betrieb.
  - Prio: Mittel · Aufwand: M

- [x] **PERF-03 — Shell-Action-Timeout/Executor**
  - Bereich: `src/python/main.py:2878–2912`
  - Maßnahme: Timeout konfigurierbar, begrenzte Parallelität.
  - Umsetzung: Neuer Config-Block `shell_actions` (`timeout_seconds` 1–3600, Default 30; `max_concurrent` 1–32, Default 4). `execute_shell_commands` nutzt ein `asyncio.Semaphore`; Befehle eines Triggers bleiben sequenziell, verschiedene Trigger laufen bis zum Limit parallel.
  - Prio: Mittel · Aufwand: M

- [-] **PERF-04 — GUI-Kaltstart messen**
  - Maßnahme: Navigation-Timing/First Paint im WebView.
  - Begründung: Ein aussagekräftiger Kaltstart-Wert entsteht nur im echten pywebview/WebView2-Fenster; jsdom-Tests messen etwas anderes. Die Messung bleibt eine manuelle Prüfung auf Zielhardware.
  - Prio: Niedrig · Aufwand: S

- [x] **PERF-05 — EventBus-Burst/Drops messen**
  - Maßnahme: 10k-Events-Burst, Drop-Zähler.
  - Ergebnis: Test `test_ten_thousand_event_burst_drops_excess` publiziert 10 000 Events auf eine nicht leerende Queue (maxsize 2000) und prüft exakt 2000 verbleibende Nachrichten, 8000 Drops sowie `dropped_by_type`. Der Burst selbst läuft in wenigen Millisekunden; die 1,5 s Testzeit sind überwiegend Import-Setup.
  - Prio: Mittel · Aufwand: S

---

## Block 4 — Tests & CI

- [x] **T-02 — Windows-Pytest-Matrix**
  - Bereich: `.github/workflows/test.yml`
  - Maßnahme: `ubuntu-latest` + `windows-latest` (Core/API).
  - Umsetzung: Matrix `os: [ubuntu-latest, windows-latest]` mit `python-version: 3.12`, `fail-fast: false`. Der Spec-Aktualitätscheck läuft auf beiden Plattformen.
  - Prio: Mittel · Aufwand: M

- [x] **T-03 — Regressionstests zu allen Befunden**
  - Fälle: Gift ohne ID (K-04), Test-Plugin (P0-03), `push_state` (P0-04), 422 (P0-05), Config-Löschen (P0-06), Dev-Fallback (P0-07), Pfad `..` (R-04), Bridge-Header (R-02), Restart-Signatur (R-03), Bundle-Pfade (P0-10).
  - Umsetzung: `test_main_bridge.py::test_gift_without_user_id_keeps_processing`, `test_base_plugin.py::test_push_state*`, `test_actions_routes.py` (422), `test_config.py::test_update_config_removes_deleted_nested_keys` + `test_write_config_creates_user_config_in_dev_fallback`, `test_path_safety.py`, `test_events_ingest.py` (Bridge-Token), `test_system.py` (Restart), `test_config_bundle.py::test_import_rejects_path_traversal`. Test-Plugin: `test_plugin_impl.py` und `test_registry.py` prüfen Plugin-Discovery/State.
  - Prio: Hoch · Aufwand: M

- [x] **T-04 — Pyright-Config + echte Fehler beheben**
  - Bereich: Projekt-Root (`pyrightconfig.json`), `gui.py:1183/1277`, `crash_manager.py:167`, `routes/actions.py:83/109/285`
  - Maßnahme: optionale Imports ausnehmen, echte Fehler fixen; optional CI non-blocking.
  - Umsetzung: `pyrightconfig.json` (Scope `src/`, `update.py`/`sandbox.py` begründet ausgenommen, Python 3.12). Behoben: `os.geteuid`-Zugriff via `_is_root()`, `LAUNCHER_HTML`/`_window`-Optionalität, `exc_info`-Tupel in `crash_manager.py`/`logger.py`, Pydantic-Defaults in `plugin_watcher.py`, `ActionTrigger`-Validierung, Duck-Typing-Cast für `HookAPI`, `gift_sync`-ID-Typ, `overlay._fade_ms`, optionale `psutil`/`cryptography`-Importe. `pyright` läuft lokal mit **0 Fehlern**; CI-Schritt non-blocking.
  - Prio: Mittel · Aufwand: M

- [x] **T-05 — GUI-Test für Sonderzeichen-IDs**
  - Bereich: `templates/gui/tests/server-manager.test.js`
  - Umsetzung: `renderServerManager action delegation` → „passes the raw instance id through the delegated listener“ (ID `a'b<c>d`).
  - Prio: Niedrig · Aufwand: S

- [-] **T-06 — Hook-Hänge-Test**
  - Bereich: `tests/test_core/test_hook_*`
  - Begründung: Ein echter Hänger lässt sich in-process nicht abbrechen (Python-Threads sind nicht unterbrechbar); die Trust-Grenze ist in `docs/security-model.md` und im `hook_loader`-Docstring dokumentiert. Die Exception-Isolation deckt `test_hook_events.py::test_broken_handler_does_not_block_others` ab. Ein Hänge-Test würde lediglich die Testsuite blockieren.
  - Prio: Niedrig · Aufwand: S

- [x] **DEP-01 — Node 22/24 in CI**
  - Bereich: `.github/workflows/test.yml` (Node 20 ist EOL)
  - Umsetzung: `node-version: 22` in Lint- und GUI-Test-Job.
  - Prio: Mittel · Aufwand: S

---

## Block 5 — Dokumentation

- [x] **D-01 — `docs/ARCHITECTURE.md` Versionsangaben korrigieren**
  - Maßnahme: v1.0.0/v2.0.0 → v1.1.0/v2.1.0 bzw. Verweis auf `version.py`.
  - Umsetzung: Versionstabelle auf `v1.1.0` / `1.0.0` / `v2.1.0` / `1.2` aktualisiert; Einleitung, Release-Dateinamen (`v<tool-version>`) und Fußzeile verweisen jetzt auf `src/core/version.py` statt auf ein festes v1.0.0.
  - Prio: Mittel · Aufwand: S

- [x] **D-02 — `docs/TODO.md` an Realität anpassen**
  - Maßnahme: Offene Punkte/Verweis auf diese Checkliste.
  - Umsetzung: `docs/TODO.md` verweist für offene Wartungsarbeit auf diese Checkliste (Blöcke 5–8); veraltete Überschrift „Release TODO (v1.0.0)“ entfernt.
  - Prio: Mittel · Aufwand: S

- [x] **D-03 — AGENTS.md CI-Beschreibung korrigieren**
  - Maßnahme: ruff/pyright/eslint-Status an Workflows angleichen.
  - Umsetzung: `AGENTS.md` §7.1 beschreibt `pyrightconfig.json` und den non-blocking CI-Schritt; §7.5 nennt die Ubuntu/Windows-Matrix, Node 22, Spec-Check und pyright; Kommandokommentar `pyright` entsprechend aktualisiert.
  - Prio: Mittel · Aufwand: S

- [x] **D-04 — `ruff.toml`-Kommentar aktuell halten**
  - Umsetzung: Header beschreibt den Ablauf ohne „deferred comment block“, der Deferred-Abschnitt stellt klar, dass außer E501 und dem bewusst ignorierten F841 aktuell keine Regel zurückgestellt ist.
  - Prio: Niedrig · Aufwand: S

- [x] **D-05 — Docstring `_as_hook_context` (siehe P0-09)**
  - Umsetzung: Docstring in `src/python/main.py` dokumentiert jetzt alle drei Eingabeformen (`HookContext`, Mapping, sonstige inkl. `None`), das fehlerfreie Fallback-Verhalten und den Rückgabewert.
  - Prio: Niedrig · Aufwand: S

- [x] **DEP-05 — GitHub-Actions-Versionen prüfen/aktualisieren**
  - Umsetzung: Am 2026-12-08 gegen die GitHub-Releases geprüft und aktualisiert: `actions/checkout@v7`, `actions/setup-python@v7`, `actions/setup-node@v7`, `actions/upload-artifact@v7`, `actions/download-artifact@v8`, `softprops/action-gh-release@v3`. Die Inputs (`name`, `path`, `cache`, `files`) bleiben unverändert; die Workflows selbst laufen erst beim nächsten Push.
  - Prio: Optional · Aufwand: S

---

## Block 6 — Hygiene

- [-] **C-01 — Gift-PNGs: Git LFS oder Asset-Paket**
  - Bereich: `assets/gifts_picture/` (1360 PNGs, ~59,6 MB)
  - Begründung: LFS wurde geprüft, aber bewusst nicht eingeführt. Die Bilder werden in die Installer gepackt und zur Laufzeit direkt aus dem Repo geliefert; LFS würde `git lfs` als Pflicht für Contributors und `lfs: true` in jedem CI-Checkout voraussetzen, sonst entstehen Pointer-Dateien und kaputte Installer. 60 MB sind für dieses Repo vertretbar; eine Auslagerung wäre eine Produktentscheidung (Download beim ersten Start) und ist hier nicht belegt nötig.
  - Prio: Niedrig · Aufwand: M

- [x] **C-02 — Lokale Artefakte bereinigen (dokumentiert)**
  - Bereich: `build/` 4,5 GB, `tools/Java`, `logs/`, `docs/api-html/`, `node_modules`
  - Umsetzung: `docs/ARCHITECTURE.md` §17 dokumentiert `python build.py clean` (entfernt `build/`, `upload.py`, `__pycache__/`) und listet die weiteren gitignorierten, gefahrlos löschbaren Verzeichnisse samt Wiederherstellung. Keine Repo-Dateien gelöscht.
  - Prio: Optional · Aufwand: S

- [x] **C-03 — Leeres Root-Verzeichnis `server/` entfernen**
  - Umsetzung: Das leere, gitignorierte `server/default/` im Arbeitsverzeichnis wurde entfernt; es wird zur Laufzeit bei Bedarf neu angelegt. Es war nie im Repository getrackt, daher keine Commit-Änderung.
  - Prio: Optional · Aufwand: S

- [x] **C-04 — Gift-Asset-Konsistenzvalidator**
  - Maßnahme: Skript für fehlende/orphaned Bilder; optional CI.
  - Umsetzung: Neues `tools/check_gift_assets.py` meldet fehlende Bilder, verwaiste Bilder und doppelte Anzeigenamen (Normalisierung identisch zur Actions-Route). `--strict` schlägt nur bei fehlenden Bildern fehl; CI-Step „Check gift assets“ im Test-Job. Tests: `tests/test_core/test_check_gift_assets.py`.
  - Prio: Niedrig · Aufwand: S

- [x] **DEP-03 — Python 3.12 beibehalten (kein Handlungsbedarf)**
  - Umsetzung: Keine Änderung; CI-Matrix und `pyrightconfig.json` bleiben auf Python 3.12.
  - Prio: Optional · Aufwand: —

- [-] **DEP-04 — Abhängigkeiten auditieren**
  - Begründung: Bewusst nicht in diesem Block ausgeführt. `pip-audit` ist nicht installiert und ein vollständiger Audit braucht Netzwerkzugriff plus ein Wartungsfenster für etwaige Upgrades; die Pins wurden nicht angetastet. Empfehlung bleibt: `pip-audit`/Dependabot im Wartungsfenster einsetzen, Sicherheits-Pins nur mit Testlauf lösen.
  - Prio: Optional · Aufwand: S

- [-] **DEP-06 — Qt/pywebview-Smoke-Test unter Windows**
  - Begründung: Ein echter Fenster-Smoke-Test braucht eine interaktive Windows-Desktop-Session (WebView2/Qt) und ist in dieser headless Umgebung nicht reproduzierbar. Die testbare Logik deckt `tests/test_core/test_gui_launcher.py` ab; der Fensterstart bleibt ein manueller Check im Release-Ablauf.
  - Prio: Niedrig · Aufwand: M

---

## Block 7 — Features

- [x] **F-01 — Event-Trace „Warum hat mein Trigger nicht gefeuert?“**
  - Prio: Hoch (nach Block 0) · Aufwand: M
  - Umsetzung: `src/core/api/services/event_trace.py` hält die letzten 200 API-Events in einem Ringpuffer (kein Persistieren, kein Eingriff in den Bridge-Pfad) und erklärt sie lazy gegen die aktuelle `actions.mca`. Status: `matched`, `disabled`, `no_commands`, `no_trigger`, `not_tiktok`, `actions_error`. Gifts werden wie in der Bridge über Name und Gift-ID geprüft. `GET /events/trace?limit=` liefert den Trace, `DELETE /events/trace` leert ihn. GUI-Karte „Letzte Events“ im Diagnostics-Tab mit Status-Spalte und Clear-Button.

- [-] **F-02 — Signierte Plugin-/Hook-Manifeste**
  - Prio: Mittel · Aufwand: M–L
  - Begründung: Bewusst zurückgestellt. Eine Signaturprüfung ist nur wirksam, wenn Schlüsselverteilung, Rotation und das Verhalten bei unsignierten Bestands-Plugins entschieden sind; ohne diese Entscheidung würde sie entweder alle bestehenden Plugins blockieren oder wirkungslos sein. Braucht eine eigene Sicherheits-/Release-Entscheidung.

- [x] **F-03 — Config-Diff + Ein-Klick-Rollback**
  - Prio: Mittel · Aufwand: S–M
  - Umsetzung: `BackupService.diff()`/`GET /backups/diff` liefert einen redigierten Unified-Diff zwischen aktuellem Ziel und Backup (YAML/JSON geparst und redigiert, URLs in Klartextdateien maskiert, 200k-Zeichen-Cap, `ValueError`→400). Ein-Klick-Rollback ist der bestehende Restore-Endpunkt, jetzt direkt aus dem Diff-Dialog erreichbar. GUI: Diff- und „Prüfen“-Buttons pro Backup-Zeile.

- [x] **F-04 — Laufzeit-Metriken im Diagnostics-Tab**
  - Prio: Mittel · Aufwand: S–M
  - Umsetzung: `GET /diagnostics/metrics` aggregiert Bridge-Metriken (best effort), EventBus-Statistiken, Plugin-Zähler, TikTok-Tracker-Snapshot und Health-Summary; ein nicht erreichbarer Bridge-/Tracker-Prozess liefert leere Felder statt HTTP 500. GUI-Karte „Laufzeit-Metriken“ im Diagnostics-Tab.

- [-] **F-05 — Overlay-Isolation (eigene Origin/CSP)**
  - Prio: Mittel · Aufwand: M
  - Begründung: Bewusst zurückgestellt. Eine eigene Origin/CSP ändert die Auslieferung der Overlays (Port, URLs, Browser-Quellen, OBS-Setup) und damit bestehende Nutzerkonfigurationen. Das braucht eine eigene Design- und Migrationentscheidung statt einer stillen Änderung im Feature-Block.

- [x] **F-06 — Plugin-State-/Manifest-Validator**
  - Prio: Mittel · Aufwand: S
  - Umsetzung: `src/core/manifest_validator.py` prüft alle Plugin-/Hook-Manifeste read-only (fehlendes/kaputtes JSON, Pydantic-Fehler, doppelte Namen, `entry_point` außerhalb des Projekts, fehlendes `register()` bei Hooks, unbekannte `depends_on`) und meldet `error`/`warning` getrennt. `GET /plugins/validate` liefert den Bericht; GUI-Karte „Plugin- & Hook-Manifeste“ listet die Probleme.

- [-] **F-07 — Trigger-Dry-Run mit Vorschau**
  - Prio: Niedrig–Mittel · Aufwand: M
  - Begründung: Bewusst zurückgestellt. Ein echter Dry-Run muss den Trigger-Pfad der Bridge inklusive Queues, Multipliern und Platzhaltern nachbilden; das berührt das Live-Verhalten und braucht eine eigene Test-/Sicherheitsentscheidung. Der Event-Trace (F-01) deckt die häufigste Frage („welcher Trigger passt?“) bereits read-only ab.

- [x] **F-08 — Backup-Integritätsprüfung**
  - Prio: Niedrig · Aufwand: S
  - Umsetzung: Jedes neue Backup erhält eine `<backup>.sha256`-Sidecar-Datei; `BackupManager.verify_backup()` meldet `True`/`False`/`None`, Retention und Auflistung ignorieren Sidecars und löschen sie mit dem Backup. `GET /backups/verify` liefert `ok`/`mismatch`/`unverified` (Altbestand ohne Sidecar gilt als „unverified“, nicht als Fehler). GUI-Button „Prüfen“ pro Backup-Zeile.

---

## Block 8 — Codequalität / Architektur (mittelfristig)

- [x] **Q-01/A-1 — `create_client` und weitere Großfunktionen schneiden**
  - Bereich: `main.py:create_client` (444 Zeilen), `_process_comment_command` (220), `updater.py:install_update` (219), `lifecycle.py:_do_start` (199)
  - Prio: Mittel · Aufwand: L
  - Umsetzung: `create_client` registriert nur noch Client/Fehler-Handler und delegiert an modulare `_handle_*_event`-Funktionen (Handler-Namen `on_gift` usw. bleiben für Tests erhalten); `_process_comment_command` nutzt `_match_comment_command`, `_comment_cooldown_active`, `_flush_conditional_comment_responses` usw. `install_update` wurde in `_resolve_release_asset`, `_download_and_extract`, `_replace_package_dir`, `_bump_manifest_version` zerlegt; `_do_start` in `_prepare_start`, `_spawn_windows/_tmux/_screen/_with_log`, `_check_immediate_exit`. Verhalten unverändert (Bridge-, Lifecycle- und Updater-Tests grün).

- [x] **Q-02 — `except Exception`-Kultur: loggen + Fehlercode**
  - Prio: Mittel · Aufwand: M
  - Umsetzung: Audit statt Code-Churn. `ruff.toml` erzwingt `BLE001`/`S110` mit dokumentierten Per-File-Ignores an den Fehlergrenzen (Entry Points, Lifecycle, API-Routen, Plugins/Hooks, Overlay). Ein Strict-Lauf ohne Ignores (`ruff check --select BLE001,S110 src`) meldet 196 Stellen, die alle in diesen dokumentierten Grenzen liegen; außerhalb davon ist `ruff check .` sauber. Breite Catches loggen und/oder rufen `report_degraded` mit Fehlercode auf; stille `except Exception: pass` außerhalb der Grenzen wurden nicht gefunden.

- [x] **Q-03/A-3 — Duplizierte Helper/Boilerplate konsolidieren**
  - Prio: Niedrig · Aufwand: M
  - Umsetzung: `core/fs_utils.atomic_replace` (vorher 2× in `hook_registry.py` und `api/registry.py`), `core/qt_hints.linux_install_hint` (vorher 2× in `gui.py` und `overlay.py`), `EventBus.release_subscription` (vorher 4× `_release_sub_q` in Event-Consumern). Triviale `_get_service`-Idiome bewusst nicht angefasst.

- [x] **Q-04 — Toten/No-op-Code entfernen**
  - Bereich: `routes/plugins.py:188–190`; `plugin_config.py:_inject_framework_fields`
  - Prio: Niedrig · Aufwand: S
  - Umsetzung: Doppelte No-op-Zuweisung `plugins_dir = get_plugins_dir()` entfernt; leere Framework-Field-Maschinerie (`_FRAMEWORK_FIELDS`, `_strip_framework_fields`, `_inject_framework_fields`) samt Aufrufen gelöscht, `load_plugin_config` arbeitet direkt mit `schema`.

- [x] **Q-05 — API-Konventionen vereinheitlichen**
  - Prio: Niedrig · Aufwand: M
  - Umsetzung: `docs/API_CONVENTIONS.md` dokumentiert die bestehenden Regeln (Basispfad `/api/v1`, `X-API-Key`, Fehler-Envelope `{"detail": ...}`, Statuscodes, Benennung, Listen-Wrapper, dünne Routen). Bewusst keine Response-Shape-Änderungen, um GUI/Bridge/Plugins nicht zu brechen.

- [x] **A-2 — „Thin routes“ herstellen**
  - Bereich: `routes/servers.py`, `routes/plugins.py`
  - Prio: Niedrig · Aufwand: M
  - Umsetzung: Die gesamte Server-Logik (Versions-/Instanzverwaltung, Downloads, Wechsel, Dateimanager) liegt jetzt in `core/api/services/server_files.py`; `routes/servers.py` enthält nur noch Modelle, Validierung und Delegation. `routes/plugins.py` bleibt bewusst unverändert (Nutzerentscheidung: nur `servers.py` extrahieren).

---

## Commit-Blöcke

| Block | Inhalt | Status |
|---|---|---|
| 0 | K-01…K-04 (F821, CI, Ruff-Pin, Regressionstest) | erledigt |
| 1 | P0-03…P0-12 (Korrektheit) | erledigt |
| 2 | R-01…R-14, P1-01…P1-08 (Sicherheit/Robustheit) | erledigt |
| 3 | P1-04…P1-06, PERF-01…PERF-05 | erledigt |
| 4 | T-02…T-06, DEP-01 | erledigt |
| 5 | D-01…D-05, DEP-05 | erledigt |
| 6 | C-01…C-04, DEP-03/04/06 | erledigt |
| 7 | F-01, F-03, F-04, F-06, F-08 (F-02/F-05/F-07 begründet zurückgestellt) | erledigt |
| 8 | Q/A-Punkte | erledigt |

**Hinweis:** Punkte, die sich als nicht belegbar oder als bewusstes Design
erweisen, werden mit `[-]` und Begründung markiert statt „blind“ geändert.
