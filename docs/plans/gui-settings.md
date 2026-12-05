# GUI Settings Plan

Ziel: GUI-Einstellungen sauber einbauen (lokal in `localStorage`), ohne Backend-Config zu vermischen.

## Punkte

- [x] 1. **Prefs-Grundlage** – zentrales `guiPrefs`-Modell (Defaults, Load/Save/Migration, Reset, Export/Import) in `templates/gui/js/`; Helper zum Anwenden auf `document.documentElement`.
- [ ] 2. **Erscheinungsbild** – Theme `dark/light/system` (System folgt `prefers-color-scheme`), UI-Skalierung, UI-Dichte (`comfortable/compact`), Akzentfarbe (Presets), Animationen reduzieren.
- [ ] 3. **GUI-Settings-UI** – eigener GUI-Einstellungsdialog (Sidebar-Footer Button) mit allen Erscheinungsbild-Optionen, Sprache sichtbar verlinkt, Reset/Export/Import.
- [ ] 4. **Tabs ausblenden** – Tabs per Checkbox aus-/einblendbar; `Status` und `Settings` sind geschützt; versteckte aktive Tabs fallen sauber auf Startseite zurück.
- [ ] 5. **Tabs neu anordnen** – Drag & Drop in der Sidebar; Reihenfolge wird gespeichert und beim Start angewendet; Reset stellt Standardreihenfolge wieder her.
- [ ] 6. **Startverhalten** – Standard-Startseite auswählbar + Option „letzten Tab merken“; Boot respektiert Prefs.
- [ ] 7. **Tests/Polish** – Vitest-Tests für Prefs/Navigation, i18n-Keys DE/EN, kleine CSS/UX-Verbesserungen, Docs/Changelog aktualisieren.

## Commit-Strategie

- Pro Punkt ein eigener Commit.
- Plan-Datei wird pro abgeschlossenem Punkt aktualisiert (Checkbox).

## Technische Notizen

- GUI-Prefs in `localStorage` (`tiktok2mc_gui_prefs`), getrennt von `config.yaml`.
- Bestehende Keys (`theme`, Sidebar-Mode) werden migriert.
- Keine Änderungen an generierten Dateien.
