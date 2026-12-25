"""Single source of truth for the main TikTok2Mc configuration schema.

Declares every config key, its default, type, validation constraints,
YAML comments, GUI metadata (categories, titles, help texts, widgets) and
secret flags. All other artifacts are derived from these declarations:

- ``defaults/config.yaml`` (user template with comments)
- ``templates/gui/js/app-65-config-schema.js`` (generated GUI schema)
- ``GET /api/v1/config/schema`` (runtime schema endpoint)
- ``validate_config_data`` (backend validation)
- ``ApiService`` redaction paths

Run ``python build.py docs`` after editing this module to regenerate
derived artifacts and the documentation.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from dataclasses import field as dc_field
from dataclasses import replace as dc_replace
from typing import Any

from core.api_base import DEFAULT_API_PORT

logger = logging.getLogger(__name__)

CATEGORY_LABELS_DE: dict[str, str] = {
    "Connection": "Verbindung",
    "Minecraft": "Minecraft",
    "System": "System",
    "Integration": "Integration",
    "Chat & Commands": "Chat & Befehle",
}
CATEGORIES: tuple[str, ...] = (
    "Connection",
    "Minecraft",
    "System",
    "Integration",
    "Chat & Commands",
)


@dataclass(frozen=True)
class ConfigField:
    """Declaration of one configuration value."""

    path: str
    type: str = "string"
    default: Any = None
    help_en: str = ""
    help_de: str = ""
    label_en: str = ""
    label_de: str = ""
    required: bool = False
    secret: bool = False
    advanced: bool = False
    readonly: bool = False
    min: int | float | None = None
    max: int | float | None = None
    pattern: str | None = None
    pattern_message_en: str = ""
    pattern_message_de: str = ""
    forbidden: tuple[Any, ...] = ()
    forbidden_message_en: str = ""
    forbidden_message_de: str = ""
    options: tuple[str, ...] = ()
    widget: str | None = None
    tags: tuple[str, ...] = ()
    item_schema: dict[str, Any] = dc_field(default_factory=dict)
    sample: Any = None


@dataclass(frozen=True)
class ConfigSection:
    """Declaration of one top-level configuration section."""

    key: str
    category: str
    order: int
    title_en: str
    desc_en: str = ""
    title_de: str = ""
    desc_de: str = ""
    widget: str | None = None
    in_yaml: bool = True
    yaml_header: str = ""
    yaml_body: str = ""
    fields: tuple[ConfigField, ...] = ()


def F(**kwargs: Any) -> ConfigField:
    """Create a :class:`ConfigField` from keyword arguments."""
    return ConfigField(**kwargs)


CONFIG_FILE_HEADER = "config_version: 1.2\n\n# =============================================================================\n#  TIKTOK2MC — CONFIGURATION FILE\n# =============================================================================\n# This is the main configuration file for TikTok2Mc.\n# Every option is explained below. Read through it carefully before your\n# first stream.\n#\n# QUICK START — MINIMUM CHANGES REQUIRED:\n#   1. Set tiktok.user to your TikTok username (without @)\n#   2. Change rcon.password to something secure\n#   3. Optionally adjust java.xms / java.xmx if RAM is limited\n#   4. Save the file and run start.exe (Windows) or sudo ./start.bin (Linux)\n#\n# FORMATTING RULES (important!):\n#   - Use SPACES only — never use the Tab key\n#   - Always put a space after the colon:  key: value  (not key:value)\n#   - For lists, use:\n#       list_name:\n#         - item1\n#         - item2\n#   - For empty lists, use:  list_name: []\n#   - Lines starting with # are comments and are ignored\n#\n# For detailed explanations of all sections, see docs/GUIDE.md.\n# =============================================================================\n"

SECTIONS: tuple[ConfigSection, ...] = (
    ConfigSection(
        key="config_version",
        category="System",
        order=100,
        title_en="Config Version",
        desc_en="",
        title_de="Config Version",
        desc_de="",
        yaml_header="",
        fields=(
            F(
                path="config_version",
                type="number",
                default=1.2,
                advanced=True,
                readonly=True,
            ),
        ),
    ),
    ConfigSection(
        key="config_advanced",
        category="System",
        order=100,
        title_en="Config Advanced",
        desc_en="",
        title_de="Config Advanced",
        desc_de="",
        yaml_header="# ---------------------------------------------------------------------------\n#  ADVANCED MODE (WEB GUI)\n# ---------------------------------------------------------------------------\n# This key is managed by the Web GUI and has no effect on\n# the backend. Do NOT change it manually unless you know what you are doing.\nconfig_advanced: false\n",
        fields=(
            F(
                path="config_advanced",
                type="boolean",
                default=False,
                advanced=False,
                readonly=True,
                help_en="This key is managed by the Web GUI and has no effect on the backend.",
                help_de="Dieser Key wird von der Web-GUI verwaltet und hat keine Auswirkung auf das Backend.",
            ),
        ),
    ),
    ConfigSection(
        key="auto_update_config",
        category="System",
        order=13,
        title_en="Auto-Update Config",
        desc_en="Automatically merge new options when the tool updates.",
        title_de="Auto-Konfigurations-Update",
        desc_de="Fügt beim Tool-Update automatisch neue Optionen hinzu, ohne deine Werte zu überschreiben.",
        yaml_header="# ---------------------------------------------------------------------------\n#  AUTO-UPDATE CONFIG\n# ---------------------------------------------------------------------------\n# When enabled (recommended), new configuration options introduced by updates\n# are automatically merged into your existing config.yaml.\n# Existing user-defined values are preserved. Only obsolete internally-managed\n# keys may be replaced or updated when required.\nauto_update_config: true\n",
        fields=(
            F(
                path="auto_update_config",
                type="boolean",
                default=True,
                help_en="When enabled (recommended), new configuration options introduced by updates are automatically merged into your existing config.yaml. Your existing values are preserved.",
                help_de="Wenn aktiviert (empfohlen), werden neue Konfigurationsoptionen, die durch Updates eingeführt werden, automatisch in deine bestehende config.yaml eingefügt. Deine vorhandenen Werte bleiben erhalten.",
            ),
        ),
    ),
    ConfigSection(
        key="show_sudo_warning",
        category="System",
        order=14,
        title_en="Sudo Warning",
        desc_en="Linux only. Warns if running without sudo, which can cause permission issues.",
        title_de="Sudo-Warnung",
        desc_de="Nur Linux. Warnt, wenn du ohne sudo läufst, was Berechtigungsprobleme verursachen kann.",
        yaml_header="# ---------------------------------------------------------------------------\n#  SUDO WARNING (Linux only — has no effect on Windows)\n# ---------------------------------------------------------------------------\n# On Linux, the supervisor (start.bin) requires root to bind low ports\n# (< 1024) and manage tmux/screen sessions.  When launched from the GUI,\n# authentication is requested automatically via pkexec (graphical prompt).\n# When launched from a terminal, use: sudo ./start.bin\n# Set to false to hide the warning if you have configured your system\n# to handle permissions without root (e.g. using a custom port >= 1024).\nshow_sudo_warning: true\n",
        fields=(
            F(
                path="show_sudo_warning",
                type="boolean",
                default=True,
                advanced=True,
                help_en="On Linux, running without sudo can cause update and permission issues. Set to false only if you have configured your system to handle permissions properly without sudo.",
                help_de="Unter Linux kann das Ausführen ohne sudo Update- und Berechtigungsprobleme verursachen. Setze dies nur auf false, wenn dein System die Berechtigungen auch ohne sudo korrekt handhabt.",
            ),
        ),
    ),
    ConfigSection(
        key="port_policy",
        category="System",
        order=18,
        title_en="Port Policy",
        desc_en="Controls what happens when a required port is already in use. Can auto-resolve to the next free port.",
        title_de="Port-Richtlinie",
        desc_de="Steuert, was passiert, wenn ein benötigter Port bereits belegt ist. Kann automatisch zum nächsten freien Port wechseln.",
        yaml_header="# ---------------------------------------------------------------------------\n#  PORT POLICY\n# ---------------------------------------------------------------------------\n# Controls what happens when a required port is already in use.\n#\n#   auto_resolve: true   — Automatically find the next free port\n#   auto_resolve: false  — Log an error and exit (safe mode)\n#\n#   session_only: true   — Changed ports are used only this session\n#   session_only: false  — Save resolved ports to config permanently\n#\n#   max_offset: 10       — How many ports to try (-1 = unlimited)\nport_policy:\n",
        yaml_body="  auto_resolve: true\n  session_only: true\n  max_offset: 10\n",
        fields=(
            F(
                path="port_policy.auto_resolve",
                type="boolean",
                default=True,
                advanced=True,
                help_en="When enabled, automatically find the next free port if the default port is already in use. When disabled, logs an error and exits.",
                help_de="Wenn aktiviert, wird automatisch der nächste freie Port gefunden, falls der Standardport bereits belegt ist. Wenn deaktiviert, wird ein Fehler protokolliert und beendet.",
            ),
            F(
                path="port_policy.session_only",
                type="boolean",
                default=True,
                advanced=True,
                help_en="When enabled, resolved ports are used only for the current session. When disabled, resolved ports are saved permanently to the config.",
                help_de="Wenn aktiviert, werden aufgelöste Ports nur für die aktuelle Sitzung verwendet. Wenn deaktiviert, werden aufgelöste Ports dauerhaft in der Konfiguration gespeichert.",
            ),
            F(
                path="port_policy.max_offset",
                type="number",
                default=10,
                advanced=True,
                min=-1,
                help_en="How many ports to try before giving up. -1 means unlimited.",
                help_de="Wie viele Ports versucht werden, bevor aufgegeben wird. -1 bedeutet unbegrenzt.",
            ),
        ),
    ),
    ConfigSection(
        key="api",
        category="Connection",
        order=4,
        title_en="API Server",
        desc_en="Configuration for the central API server that powers the dashboard and internal communication.",
        title_de="API-Server",
        desc_de="Konfiguration des zentralen API-Servers, der das Dashboard und die interne Kommunikation antreibt.",
        yaml_header="# ---------------------------------------------------------------------------\n#  API SERVER CONFIGURATION\n# ---------------------------------------------------------------------------\n# The central API server address and port.\n# Interactive API documentation: http://localhost:<port>/docs\napi:\n",
        yaml_body=(
            f"  # Port that the central API server listens on (default: {DEFAULT_API_PORT}).\n"
            "  # Change this if you have another service on the same port.\n"
            f"  port: {DEFAULT_API_PORT}\n"
        ),
        fields=(
            F(
                path="api.port",
                type="number",
                default=DEFAULT_API_PORT,
                advanced=True,
                min=1,
                max=65535,
                help_en="Port that the central API server listens on. Default: 29185. Only change if you need a different port; the dashboard and internal services follow this setting.",
                help_de="Port, auf dem der zentrale API-Server lauscht. Standard: 29185. Nur ändern, wenn du einen anderen Port benötigst; Dashboard und interne Dienste folgen dieser Einstellung.",
            ),
        ),
    ),
    ConfigSection(
        key="server_host",
        category="Connection",
        order=2,
        title_en="Server Address",
        desc_en="Controls which network interfaces the tool listens on.",
        title_de="Server-Adresse",
        desc_de="Steuert, an welchen Netzwerkschnittstellen das Tool lauscht.",
        yaml_header='# ---------------------------------------------------------------------------\n#  SERVER BIND ADDRESS\n# ---------------------------------------------------------------------------\n# Controls which network interfaces the servers listen on.\n#   "127.0.0.1"  — Local access only (default, safe)\n#   "0.0.0.0"    — Allow access from other devices on your network\n#   "<IP>"       — Bind to a specific network interface\n#\n# Interactive API documentation: http://localhost:<api.port>/docs\nserver_host: "127.0.0.1"\n',
        fields=(
            F(
                path="server_host",
                type="string",
                default="127.0.0.1",
                advanced=False,
                required=True,
                help_en='Controls which network interfaces the servers listen on. "127.0.0.1" means local access only (default, safe). "0.0.0.0" allows access from other devices on your network. The API port is configured under api.port.',
                help_de='Steuert, an welchen Netzwerkschnittstellen die Server lauschen. "127.0.0.1" bedeutet nur lokaler Zugriff (Standard, sicher). "0.0.0.0" erlaubt Zugriff von anderen Geräten in deinem Netzwerk. Der API-Port wird unter api.port konfiguriert.',
                pattern="^(\\d{1,3}\\.){3}\\d{1,3}$|^0\\.0\\.0\\.0$|^127\\.0\\.0\\.1$",
                pattern_message_en="Must be a valid IP address like 127.0.0.1 or 0.0.0.0.",
                pattern_message_de="Muss eine gültige IP-Adresse wie 127.0.0.1 oder 0.0.0.0 sein.",
            ),
        ),
    ),
    ConfigSection(
        key="api_key",
        category="System",
        order=19,
        title_en="API Key",
        desc_en="Optional API key for authentication when the server is exposed beyond localhost.",
        title_de="API-Schlüssel",
        desc_de="Optionaler API-Schlüssel für die Authentifizierung, wenn der Server über localhost hinaus erreichbar ist.",
        yaml_header='# ---------------------------------------------------------------------------\n#  API KEY\n# ---------------------------------------------------------------------------\n# Optional API key for authentication when the server is exposed beyond\n# localhost.  When set, all non-localhost requests must include the header:\n#\n#   X-API-Key: <your_api_key>\n#\n# Leave empty to disable authentication (safe when server_host is 127.0.0.1).\napi_key: ""\n',
        fields=(
            F(
                path="api_key",
                type="password",
                default="",
                advanced=True,
                help_en="Optional API key for authentication. When set, all non-localhost requests must include the X-API-Key header. Leave empty to disable authentication.",
                help_de="Optionaler API-Schlüssel für die Authentifizierung. Wenn gesetzt, müssen alle Nicht-Localhost-Anfragen den X-API-Key-Header enthalten. Lasse leer, um die Authentifizierung zu deaktivieren.",
                secret=True,
            ),
        ),
    ),
    ConfigSection(
        key="control_method",
        category="Connection",
        order=3,
        title_en="Control Method",
        desc_en="How the tool communicates with your streaming software.",
        title_de="Steuerungsmethode",
        desc_de="Wie das Tool mit deiner Streaming-Software kommuniziert.",
        yaml_header="# ---------------------------------------------------------------------------\n#  CONTROL METHOD\n# ---------------------------------------------------------------------------\n# How the tool communicates with your streaming software.\n#\n#   DCS (Direct Control System) — RECOMMENDED\n#     Best performance, lowest latency, full feature access.\n#     Use with: OBS Studio, vMix, Streamlabs Desktop.\n#\n#   ICS (Interface Control System)\n#     Uses graphical interface. Slower, fewer features.\n#     Required for: TikTok Live Studio, Twitch Studio.\ncontrol_method: DCS\n",
        fields=(
            F(
                path="control_method",
                type="string",
                default="DCS",
                options=("DCS", "ICS"),
                help_en="How the tool communicates with your streaming software. DCS (Direct Control System) is recommended for OBS Studio, vMix, and Streamlabs Desktop. ICS (Interface Control System) is required for TikTok Live Studio and Twitch Studio.",
                help_de="Wie das Tool mit deiner Streaming-Software kommuniziert. DCS (Direct Control System) wird für OBS Studio, vMix und Streamlabs Desktop empfohlen. ICS (Interface Control System) ist für TikTok Live Studio und Twitch Studio erforderlich.",
            ),
        ),
    ),
    ConfigSection(
        key="shutdown",
        category="System",
        order=12,
        title_en="Auto-Shutdown",
        desc_en="Automatically shuts down the tool after your live stream ends.",
        title_de="Auto-Herunterfahren",
        desc_de="Fährt das Tool automatisch herunter, nachdem dein Live-Stream endet.",
        yaml_header="# ---------------------------------------------------------------------------\n#  AUTO-SHUTDOWN\n# ---------------------------------------------------------------------------\n# When enabled, the tool shuts down automatically after your live stream ends.\n# A countdown gives you time to cancel (type 'stop' in the console).\nshutdown:\n",
        yaml_body="  enabled: true\n  delay_seconds: 30\n",
        fields=(
            F(
                path="shutdown.enabled",
                type="boolean",
                default=True,
                help_en="When enabled, the tool shuts down automatically after your live stream ends.",
                help_de="Wenn aktiviert, fährt sich das Tool automatisch herunter, nachdem dein Live-Stream endet.",
            ),
            F(
                path="shutdown.delay_seconds",
                type="number",
                default=30,
                min=0,
                max=3600,
                help_en='Seconds to wait before shutting down. A countdown gives you time to cancel by typing "stop" in the console.',
                help_de='Sekunden bis zum Herunterfahren. Ein Countdown gibt dir Zeit zum Abbrechen, indem du „stop" in die Konsole tippst.',
            ),
        ),
    ),
    ConfigSection(
        key="mc_version",
        category="Minecraft",
        order=6,
        title_en="Minecraft Version",
        desc_en="The Minecraft version the server runs on. Used for version-aware features.",
        title_de="Minecraft-Version",
        desc_de="Die Minecraft-Version, auf der der Server läuft. Wird für versionsabhängige Funktionen verwendet.",
        yaml_header='# ---------------------------------------------------------------------------\n#  MINECRAFT VERSION\n# ---------------------------------------------------------------------------\n# The Minecraft server version to use (PaperMC build).\n# SAFE versions: 26.3 (tested & confirmed working, default),\n#                1.21.11 (tested & confirmed working).\n# Other versions are UNTESTED and may break functionality.\n# Managed by the Web GUI (Advanced Settings). Do not edit manually.\nmc_version: "26.3"\n',
        fields=(F(path="mc_version", type="string", default="26.3", advanced=True),),
    ),
    ConfigSection(
        key="java",
        category="Minecraft",
        order=5,
        title_en="Minecraft Server",
        desc_en="Controls how much RAM the Minecraft server uses and which port it runs on.",
        title_de="Minecraft-Server",
        desc_de="Steuert, wie viel RAM der Minecraft-Server verwendet und auf welchem Port er läuft.",
        yaml_header="# ===========================================================================\n#  MINECRAFT SERVER (JAVA)\n# ===========================================================================\njava:\n",
        yaml_body='  # Custom Java executable path (optional).\n  # If set, this path is used instead of searching the system PATH.\n  # Example: "C:\\Program Files\\Java\\jdk-25\\bin\\java.exe" (Windows)\n  # Example: "/usr/lib/jvm/java-25-openjdk/bin/java" (Linux)\n  path: ""\n\n  # RAM allocation. \'G\' = Gigabytes.\n  # Using the same value for xms (initial) and xmx (maximum) is recommended.\n  # Default: 4G — reduce to 2G or 1G if your system has less than 8 GB RAM.\n  # Low RAM may cause lag, slow chunk loading, or server crashes.\n  xms: 4G\n  xmx: 4G\n\n  # Minecraft server port (default: 25565)\n  port: 25565\n',
        fields=(
            F(path="java.path", type="string", default=""),
            F(
                path="java.xms",
                type="string",
                default="4G",
                pattern="^\\d+[GgMm]$",
                help_en="Initial RAM allocation for the Minecraft server. 'G' = Gigabytes. Using the same value for xms and xmx is recommended. Default is 4G. Reduce to 2G or 1G if your system has less than 8 GB RAM. Low RAM may cause lag or crashes.",
                help_de='Anfängliche RAM-Zuweisung für den Minecraft-Server. „G" = Gigabyte. Es wird empfohlen, für xms und xmx den gleichen Wert zu verwenden. Standard ist 4G. Reduziere auf 2G oder 1G, wenn dein System weniger als 8 GB RAM hat. Zu wenig RAM kann zu Verzögerungen oder Abstürzen führen.',
                pattern_message_en="Invalid format. Use e.g. 4G or 512M.",
                pattern_message_de="Ungültiges Format. Verwende z. B. 4G oder 512M.",
            ),
            F(
                path="java.xmx",
                type="string",
                default="4G",
                pattern="^\\d+[GgMm]$",
                help_en="Maximum RAM allocation. Should match xms for stable performance. 'G' = Gigabytes.",
                help_de='Maximale RAM-Zuweisung. Sollte für stabile Leistung xms entsprechen. „G" = Gigabyte.',
                pattern_message_en="Invalid format. Use e.g. 4G or 512M.",
                pattern_message_de="Ungültiges Format. Verwende z. B. 4G oder 512M.",
            ),
            F(
                path="java.port",
                type="number",
                default=25565,
                advanced=True,
                min=1,
                max=65535,
                help_en="Minecraft server port. Default: 25565. Only change if you changed it in server.properties.",
                help_de="Minecraft-Server-Port. Standard: 25565. Nur ändern, wenn du ihn in server.properties geändert hast.",
            ),
        ),
    ),
    ConfigSection(
        key="rcon",
        category="Connection",
        order=1,
        title_en="Remote Console (RCON)",
        desc_en="RCON allows the tool to send commands to your Minecraft server. Keep this enabled.",
        title_de="Remote Console (RCON)",
        desc_de="RCON erlaubt dem Tool, Befehle an deinen Minecraft-Server zu senden. Lasse diese Option aktiviert.",
        yaml_header="# ===========================================================================\n#  REMOTE CONSOLE (RCON)\n# ===========================================================================\n# RCON allows the tool to send commands to the Minecraft server.\n# IMPORTANT: Keep this enabled — disabling it breaks most functionality.\nrcon:\n",
        yaml_body='  enabled: true\n\n  # Set a secure password. The tool will ask you to set one on first start\n  # if this is left empty.\n  password: ""\n\n  # RCON port (default: 25575)\n  port: 25575\n\n  # Direct RCON command endpoint (POST /api/v1/rcon/command) for the\n  # dashboard console and extensions. Disabled by default for security and\n  # stability — direct commands bypass the bridge\'s RCON queue and\n  # throttling. Set to true to enable it (the dashboard Console tab needs\n  # it); the queue path keeps working either way.\n  http_command_api: false\n',
        fields=(
            F(
                path="rcon.enabled",
                type="boolean",
                default=True,
                advanced=True,
                help_en="RCON allows the tool to send commands to your Minecraft server. IMPORTANT: Keep this enabled — disabling it breaks most functionality.",
                help_de="RCON erlaubt dem Tool, Befehle an deinen Minecraft-Server zu senden. WICHTIG: Lasse dies aktiviert — Deaktivieren bricht die meisten Funktionen.",
            ),
            F(
                path="rcon.password",
                type="password",
                default="",
                required=True,
                help_en="Set a secure password. The tool will ask you to set one on first start if this is left empty.",
                help_de="Lege ein sicheres Passwort fest. Das Tool fragt dich beim ersten Start danach, wenn dieses Feld leer bleibt.",
                secret=True,
            ),
            F(
                path="rcon.port",
                type="number",
                default=25575,
                advanced=True,
                min=1,
                max=65535,
                help_en="RCON port. Default: 25575. Only change if you changed it in server.properties.",
                help_de="RCON-Port. Standard: 25575. Nur ändern, wenn du ihn in server.properties geändert hast.",
            ),
            F(
                path="rcon.http_command_api",
                type="boolean",
                default=False,
                help_en="Direct command endpoint (POST /api/v1/rcon/command) used by the dashboard Console tab. Disabled by default for security and stability — direct commands bypass the bridge's RCON queue and throttling. Enable only if you use the console or extensions need it; trigger actions keep working via the queue either way.",
                help_de="Direkter Befehls-Endpunkt (POST /api/v1/rcon/command), den der Konsole-Tab im Dashboard nutzt. Aus Sicherheits- und Stabilitätsgründen standardmäßig deaktiviert — direkte Befehle umgehen die RCON-Queue und das Throttling der Bridge. Aktiviere ihn nur, wenn du die Konsole nutzt oder Erweiterungen ihn brauchen; Trigger-Aktionen funktionieren über die Queue weiterhin.",
            ),
        ),
    ),
    ConfigSection(
        key="shell_actions",
        category="System",
        order=21,
        title_en="Shell Actions",
        desc_en="",
        title_de="Shell Actions",
        desc_de="",
        yaml_header="# ===========================================================================\n#  SHELL ACTIONS (`&` COMMANDS)\n# ===========================================================================\n# `&`-actions in data/actions.mca run a program on this PC (no shell).\n# They are executed in a worker thread, so a slow command never blocks the\n# bridge. This section controls how long one command may run and how many\n# commands may run at the same time.\nshell_actions:\n",
        yaml_body="  # Kill a single command after this many seconds (1–3600).\n  timeout_seconds: 30\n\n  # Maximum number of `&` commands running concurrently (1–32). Further\n  # commands wait in the bridge; they are not dropped.\n  max_concurrent: 4\n",
        fields=(
            F(
                path="shell_actions.timeout_seconds",
                type="integer",
                default=30,
                min=1,
                max=3600,
                help_en="Kill a single shell command after this many seconds (1–3600).",
                help_de="Beendet einen einzelnen Shell-Befehl nach dieser Anzahl an Sekunden (1–3600).",
            ),
            F(
                path="shell_actions.max_concurrent",
                type="integer",
                default=4,
                min=1,
                max=32,
                help_en="Maximum number of & commands running concurrently (1–32).",
                help_de="Maximale Anzahl gleichzeitig laufender &-Befehle (1–32).",
            ),
        ),
    ),
    ConfigSection(
        key="tiktok",
        category="Connection",
        order=0,
        title_en="TikTok Live",
        desc_en="Connect the tool to your TikTok live stream. Set your username and connection behavior.",
        title_de="TikTok Live",
        desc_de="Verbinde das Tool mit deinem TikTok-Live-Stream. Lege deinen Benutzernamen und das Verbindungsverhalten fest.",
        yaml_header="# ===========================================================================\n#  TIKTOK LIVE\n# ===========================================================================\ntiktok:\n",
        yaml_body='  # Your TikTok username — without the @ symbol.\n  user: your_tiktok_username\n\n  # Seconds to wait before attempting to reconnect after a connection loss.\n  reconnect_delay_seconds: 30\n\n  # Connection-failure protection. Repeated failed connection attempts can make\n  # TikTok block your device for a while. When enabled, after\n  # `max_connect_fails` consecutive failed attempts the tool pauses reconnecting\n  # and shows a warning in the GUI where you can choose to re-enable the\n  # connection or keep it disabled.\n  #   failed_connection_popup_enabled: true/false  (master switch for the popup)\n  #   max_connect_fails: number of failed attempts before pausing (e.g. 5)\n  failed_connection_popup_enabled: true\n  max_connect_fails: 5\n\n  # How often (in seconds) the gift revenue log file is saved to disk.\n  # The log is stored at data/gift_revenue_log.jsonl.\n  autosave_interval_seconds: 60\n\n  # USD payout per diamond used to estimate gift revenue.\n  # Default: 0.004 (creator cash-out per diamond). Adjust to your region/package.\n  diamond_value_usd: 0.004\n\n  # Follow tracking — prevents viewers from farming the follow trigger\n  # by repeatedly unfollowing and refollowing. Followers are stored in a\n  # small SQLite database (fast even with 100K+ entries; legacy .txt lists\n  # are imported automatically).\n  #\n  #   mode: "all_time"  — Tracks follows across ALL streams (default).\n  #                        Once a user is recorded, their future follows\n  #                        are ignored — even after restarting the tool.\n  #         "per_stream" — Resets the tracked list every time the tool starts.\n  #                        Each stream starts fresh.\n  #\n  # NOTE: Only new follows that happen while the tool is running AND\n  # connected to a live stream are tracked. Users who already followed\n  # before the tool was running cannot be detected — they will trigger\n  # a follow action the first time they follow during a tracked stream.\n  follow_tracking:\n    mode: "all_time"\n\n  # Like rate limiting — caps how many likes a single viewer can contribute\n  # to the like counter per rolling minute. This prevents a single account\n  # from farming like-trigger milestones by spamming likes.\n  #\n  #   enabled: false                   — Default: disabled.\n  #   max_per_user_per_minute: 500     — Maximum likes counted per viewer\n  #                                      in any rolling 60-second window.\n  #                                      Set to 0 for an unlimited rate.\n  #\n  # Likes above the limit are ignored by the like counter (and therefore by\n  # like_triggers), but other viewers are unaffected.\n  like_rate_limit:\n    enabled: false\n    max_per_user_per_minute: 500\n',
        fields=(
            F(
                path="tiktok.user",
                type="string",
                default="your_tiktok_username",
                required=True,
                help_en="Your TikTok username — without the @ symbol. This is required for the tool to connect to your live stream.",
                help_de="Dein TikTok-Benutzername — ohne das @-Zeichen. Dies ist erforderlich, damit sich das Tool mit deinem Live-Stream verbinden kann.",
                forbidden=("your_tiktok_username",),
                forbidden_message_en="Please change the default username to your actual TikTok username.",
                forbidden_message_de="Bitte ändere den Standard-Benutzernamen zu deinem echten TikTok-Benutzernamen.",
            ),
            F(
                path="tiktok.reconnect_delay_seconds",
                type="number",
                default=30,
                min=0,
                help_en="Seconds to wait before attempting to reconnect after a connection loss.",
                help_de="Sekunden, die vor dem erneuten Verbindungsversuch nach einem Verbindungsverlust gewartet werden.",
            ),
            F(
                path="tiktok.failed_connection_popup_enabled",
                type="boolean",
                default=True,
                help_en="When enabled, after the configured number of consecutive failed connection attempts the tool pauses reconnecting and shows a warning in the GUI where you can choose to reconnect or keep the connection disabled. Repeated failed attempts can make TikTok block your device.",
                help_de="Wenn aktiviert, pausiert das Tool nach der konfigurierten Anzahl aufeinanderfolgender fehlgeschlagener Verbindungsversuche das Wiederverbinden und zeigt eine Warnung in der GUI, in der du wählen kannst, ob du erneut verbinden oder die Verbindung deaktiviert lassen möchtest. Wiederholte Fehlversuche können dazu führen, dass TikTok dein Gerät blockiert.",
            ),
            F(
                path="tiktok.max_connect_fails",
                type="number",
                default=5,
                min=1,
                help_en="Number of consecutive failed connection attempts after which the tool pauses reconnecting and shows the warning popup. Set to 1 to pause after the first failure.",
                help_de="Anzahl aufeinanderfolgender fehlgeschlagener Verbindungsversuche, nach denen das Tool das Wiederverbinden pausiert und das Warn-Popup anzeigt. Setze 1, um nach dem ersten Fehlversuch zu pausieren.",
            ),
            F(
                path="tiktok.autosave_interval_seconds",
                type="number",
                default=60,
                min=1,
                help_en="How often (in seconds) the gift revenue log file is saved to disk. The log is stored at data/gift_revenue_log.jsonl.",
                help_de="Wie oft (in Sekunden) die Geschenk-Umsatzlog-Datei auf der Festplatte gespeichert wird. Die Log-Datei liegt unter data/gift_revenue_log.jsonl.",
            ),
            F(path="tiktok.diamond_value_usd", type="number", default=0.004),
            F(path="tiktok.follow_tracking", type="object"),
            F(
                path="tiktok.follow_tracking.mode",
                type="string",
                default="all_time",
                options=("all_time", "per_stream"),
                help_en="all_time tracks follows across ALL streams. Once a user is recorded, their future follows are ignored even after restarting. per_stream resets the list every time the tool starts.",
                help_de="all_time verfolgt Follower über ALLE Streams hinweg. Sobald ein Nutzer erfasst wurde, werden zukünftige Follows auch nach einem Neustart ignoriert. per_stream setzt die Liste bei jedem Start des Tools zurück.",
            ),
            F(
                path="tiktok.like_rate_limit",
                type="object",
                help_en="Caps how many likes a single viewer can add to the like counter per rolling minute. This stops one account from farming like-trigger milestones. Likes above the limit are ignored by like triggers; other viewers are unaffected. Disabled by default.",
                help_de="Begrenzt, wie viele Likes ein einzelner Zuschauer pro rollender Minute zum Like-Zähler beitragen kann. Das verhindert, dass ein Account Like-Trigger-Meilensteine durch Like-Spam farmt. Likes über dem Limit werden von Like-Triggern ignoriert; andere Zuschauer sind nicht betroffen. Standardmäßig deaktiviert.",
            ),
            F(
                path="tiktok.like_rate_limit.enabled",
                type="boolean",
                default=False,
                help_en="Enable the per-viewer like limit. Disabled by default.",
                help_de="Aktiviert das Like-Limit pro Zuschauer. Standardmäßig deaktiviert.",
            ),
            F(
                path="tiktok.like_rate_limit.max_per_user_per_minute",
                type="number",
                default=500,
                min=0,
                help_en="Maximum likes counted per viewer in any rolling 60-second window. Example: 500 means one viewer can contribute at most 500 likes per minute. Set to 0 for no limit.",
                help_de="Maximale Likes, die pro Zuschauer in einem rollenden 60-Sekunden-Fenster gezählt werden. Beispiel: 500 bedeutet, dass ein Zuschauer höchstens 500 Likes pro Minute beitragen kann. 0 bedeutet unbegrenzt.",
            ),
        ),
    ),
    ConfigSection(
        key="analytics",
        category="System",
        order=17,
        title_en="Stream Analytics",
        desc_en="Controls the local SQLite analytics store for stream sessions, viewer/gift details, top lists, aggregates and retention.",
        title_de="Stream-Analytics",
        desc_de="Steuert den lokalen SQLite-Analytics-Speicher für Stream-Sessions, Viewer-/Geschenk-Details, Top-Listen, Aggregate und Aufbewahrung.",
        yaml_header="# ===========================================================================\n#  STREAM ANALYTICS\n# ===========================================================================\n# Collects detailed stream statistics in a local SQLite database\n# (data/analytics.sqlite3). Event handlers only update in-memory counters; a\n# background writer batches them to disk, so long streams and event bursts\n# never block the bridge.\n#\n# The classic data/sessions.jsonl and data/revenue_log.jsonl files are still\n# written unchanged, so existing tools and older app versions keep working.\nanalytics:\n",
        yaml_body='  # Master switch. false = no analytics database writes at all.\n  enabled: true\n\n  # Which tiers are stored. Session totals are always kept in memory while a\n  # stream runs; these flags only control what is persisted.\n  store:\n    # Per-viewer rows (gifts, likes, comments, follows, shares, joins).\n    viewer_details: true\n    # Per-gift rows (events, units, diamonds, value, unique gifters).\n    gift_details: true\n    # Top lists (top gifters/likers/commenters/gifts, largest gift/combo).\n    # Kept even when viewer_details/gift_details are disabled.\n    top_lists: true\n    # All-time viewer/gift totals and daily rollups.\n    lifetime_aggregates: true\n    # Store comment text. Default off for privacy.\n    comment_text: false\n    # Store a raw event log. Default off; high volume on busy streams.\n    raw_events: false\n\n  # Number of entries per top list.\n  top_n: 10\n\n  # Maximum distinct viewers tracked per session. Beyond this, events are\n  # merged into an "__other__" bucket instead of growing memory without bound.\n  max_tracked_viewers: 50000\n\n  # Seconds between background flushes to SQLite (15-60 is a good range).\n  flush_interval_seconds: 30\n\n  # How long data is kept. 0 = unlimited.\n  retention:\n    # Per-viewer / per-gift detail rows and session top lists.\n    details_days: 90\n    # Session summary rows.\n    summaries_days: 0\n    # Optional raw event log.\n    raw_events_days: 7\n    # All-time viewer/gift aggregates and daily rollups.\n    aggregates_days: 0\n',
        fields=(
            F(
                path="analytics.enabled",
                type="boolean",
                default=True,
                help_en="Master switch for local analytics storage. When disabled, no analytics data is written to SQLite.",
                help_de="Hauptschalter für die lokale Analytics-Speicherung. Wenn deaktiviert, werden keine Analytics-Daten in SQLite geschrieben.",
                advanced=False,
            ),
            F(path="analytics.store", type="object"),
            F(
                path="analytics.store.viewer_details",
                type="boolean",
                default=True,
                help_en="Store per-viewer rows (gifts, likes, comments, follows, shares, joins) for each session.",
                help_de="Speichert pro Viewer und Session Details (Geschenke, Likes, Kommentare, Follows, Shares, Joins).",
            ),
            F(
                path="analytics.store.gift_details",
                type="boolean",
                default=True,
                help_en="Store per-gift rows (events, units, diamonds, value, unique gifters) for each session.",
                help_de="Speichert pro Geschenk und Session Details (Events, Einheiten, Diamanten, Wert, eindeutige Gifter).",
            ),
            F(
                path="analytics.store.top_lists",
                type="boolean",
                default=True,
                help_en="Store top lists such as top gifters, likers, commenters and gifts.",
                help_de="Speichert Top-Listen wie Top-Gifter, Top-Liker, Top-Kommentierer und Top-Geschenke.",
            ),
            F(
                path="analytics.store.lifetime_aggregates",
                type="boolean",
                default=True,
                help_en="Store all-time viewer/gift totals and daily rollups.",
                help_de="Speichert Allzeit-Viewer-/Geschenk-Summen und tägliche Rollups.",
            ),
            F(
                path="analytics.store.comment_text",
                type="boolean",
                default=False,
                help_en="Store comment text in analytics. Disabled by default for privacy.",
                help_de="Speichert Kommentartext in Analytics. Standardmäßig aus Datenschutzgründen deaktiviert.",
            ),
            F(
                path="analytics.store.raw_events",
                type="boolean",
                default=False,
                help_en="Store a raw event log. Disabled by default; can grow quickly on busy streams.",
                help_de="Speichert ein Roh-Event-Log. Standardmäßig deaktiviert; kann bei aktiven Streams schnell wachsen.",
            ),
            F(
                path="analytics.top_n",
                type="number",
                default=10,
                help_en="Number of entries kept per top list.",
                help_de="Anzahl der Einträge pro Top-Liste.",
            ),
            F(
                path="analytics.max_tracked_viewers",
                type="number",
                default=50000,
                help_en='Maximum distinct viewers tracked per session before extra viewers are merged into "__other__".',
                help_de='Maximale Anzahl unterschiedlicher Viewer pro Session, bevor weitere in "__other__" zusammengefasst werden.',
            ),
            F(
                path="analytics.flush_interval_seconds",
                type="number",
                default=30,
                help_en="Seconds between background SQLite flushes (15-60 is a good range).",
                help_de="Sekunden zwischen Hintergrund-Flushes nach SQLite (15-60 ist ein guter Bereich).",
            ),
            F(path="analytics.retention", type="object"),
            F(
                path="analytics.retention.details_days",
                type="number",
                default=90,
                help_en="Days to keep per-viewer/per-gift detail rows and top lists. 0 = unlimited.",
                help_de="Tage, wie lange Viewer-/Geschenk-Details und Top-Listen behalten werden. 0 = unbegrenzt.",
            ),
            F(
                path="analytics.retention.summaries_days",
                type="number",
                default=0,
                help_en="Days to keep session summary rows. 0 = unlimited.",
                help_de="Tage, wie lange Session-Zusammenfassungen behalten werden. 0 = unbegrenzt.",
            ),
            F(
                path="analytics.retention.raw_events_days",
                type="number",
                default=7,
                help_en="Days to keep the optional raw event log. 0 = unlimited.",
                help_de="Tage, wie lange das optionale Roh-Event-Log behalten wird. 0 = unbegrenzt.",
            ),
            F(
                path="analytics.retention.aggregates_days",
                type="number",
                default=0,
                help_en="Days to keep lifetime aggregates and daily rollups. 0 = unlimited.",
                help_de="Tage, wie lange Lifetime-Aggregate und Tages-Rollups behalten werden. 0 = unbegrenzt.",
            ),
        ),
    ),
    ConfigSection(
        key="gifts",
        category="System",
        order=20,
        title_en="Gifts",
        desc_en="Gift synchronization settings.",
        title_de="Geschenke",
        desc_de="Einstellungen zur Geschenk-Synchronisierung.",
        yaml_header="# ===========================================================================\n# GIFT CATALOG SYNC\n# ===========================================================================\n# The gift ID→name database (core/gifts.json) is auto-refreshed from TikTok's\n# official live-gift endpoint at app start (and on demand via the GUI button\n# in the Actions editor). The factory template (defaults/gifts.json) is never\n# modified, so a stale/missing catalog still has a shipped fallback.\ngifts:\n",
        yaml_body='  auto_sync: true\n  # Source: "auto" (official endpoint, then antiops GitHub mirror fallback),\n  # "official" (TikTok endpoint only), or "fallback" (antiops mirror only).\n  source: "auto"\n',
        fields=(
            F(path="gifts.auto_sync", type="boolean", default=True),
            F(
                path="gifts.source",
                type="string",
                default="auto",
                options=("auto", "official", "fallback"),
            ),
        ),
    ),
    ConfigSection(
        key="like_triggers",
        category="Chat & Commands",
        order=24,
        title_en="Like Triggers",
        desc_en="Fire actions when total stream likes reach a threshold. Each trigger activates at a defined interval and runs a command from actions.mca.",
        title_de="Like-Trigger",
        desc_de="Lösen Aktionen aus, wenn die Gesamtzahl der Stream-Likes einen Schwellenwert erreicht. Jeder Trigger wird bei einem definierten Intervall aktiviert und führt einen Befehl aus actions.mca aus.",
        widget="like-triggers",
        yaml_header='# ===========================================================================\n#  LIKE TRIGGERS\n# ===========================================================================\n# Like triggers fire when the total stream likes reach a threshold.\n# You can define multiple triggers with different intervals.\n#\n# Each entry requires:\n#   id       — A unique name for this trigger (used in logs)\n#   every    — Like interval between activations (e.g., 100 = every 100 likes)\n#   function — The trigger name used in data/actions.mca (connects config to command)\n#   payload  — (optional) A label passed with the trigger (default: "Community")\n#   enabled  — (optional) Set to false to disable without deleting (default: true)\n#\n# Example: With "every: 100" and function "likes", the trigger fires every\n# 100 likes and executes whatever command you wrote for "likes" in actions.mca.\nlike_triggers:\n',
        yaml_body="  - id: likes_standard\n    every: 100\n    function: likes\n    payload: Community\n    enabled: true\n\n  - id: likes_100k\n    every: 100_000\n    function: like_2\n    payload: Community\n    enabled: true\n",
        fields=(
            F(
                widget="like-triggers",
                type="array",
                item_schema={
                    "id": "string",
                    "every": "integer",
                    "function": "string",
                    "payload": "string",
                    "enabled": "boolean",
                },
                path="like_triggers",
                default=[
                    {
                        "id": "likes_standard",
                        "every": 100,
                        "function": "likes",
                        "payload": "Community",
                        "enabled": True,
                    },
                    {
                        "id": "likes_100k",
                        "every": 100000,
                        "function": "like_2",
                        "payload": "Community",
                        "enabled": True,
                    },
                ],
            ),
            F(
                path="like_triggers[].every",
                type="integer",
                default=100,
                min=1,
                help_en="How many likes between each activation. Example: 100 means the trigger fires when likes hit 100, then 200, then 300, and so on.",
                help_de="Wie viele Likes zwischen den Auslösungen. Beispiel: 100 löst bei 100, 200, 300 usw. aus.",
            ),
            F(
                path="like_triggers[].function",
                type="string",
                default="likes",
                help_en='The trigger name from your Actions Editor. Write a command for this name there — it will run every time this trigger fires. Example: if you set this to "likes", create a "likes" trigger in actions.mca.',
                help_de='Der Trigger-Name aus deinem Aktions-Editor. Schreibe dort einen Befehl für diesen Namen — er wird bei jeder Auslösung ausgeführt. Beispiel: Wenn du „likes" eingibst, erstelle einen „likes"-Trigger in actions.mca.',
            ),
            F(
                path="like_triggers[].payload",
                type="string",
                default="Community",
                help_en='This text replaces {user} in your actions.mca command. For example: setting it to "Community" means {user} becomes "Community". Leave as "Community" if unsure.',
                help_de='Dieser Text ersetzt {user} in deinem actions.mca-Befehl. Beispiel: „Community" bedeutet, {user} wird zu „Community". Lass „Community" stehen, wenn unsicher.',
            ),
            F(
                path="like_triggers[].enabled",
                type="boolean",
                default=True,
                help_en="Turn off to pause this trigger without deleting it.",
                help_de="Deaktiviere, um diesen Trigger zu pausieren, ohne ihn zu löschen.",
            ),
        ),
    ),
    ConfigSection(
        key="console",
        category="System",
        order=8,
        title_en="Console Visibility",
        desc_en="Controls which windows and processes are shown when the tool starts.",
        title_de="Konsolen-Sichtbarkeit",
        desc_de="Steuert, welche Fenster und Prozesse beim Start des Tools angezeigt werden.",
        yaml_header="# ===========================================================================\n#  CONSOLE VISIBILITY\n# ===========================================================================\n# Controls which windows / processes are shown on screen.\n# Changing these affects what you see when the tool starts.\nconsole:\n",
        yaml_body="  # Visibility level:\n  #   0 — Off:       Hides everything\n  #   1 — Silent:    Hides console, keeps GUI and overlays (recommended)\n  #   2 — Standard:  Shows main windows\n  #   3 — Advanced:  Also shows background services\n  #   4 — Debug:     Shows all enabled processes\n  #   5 — Override:  Shows every process (even disabled ones, debugging only)\n  log_level: 1\n\n  # Show the main console window.\n  visible: true\n\n  # If true, the script stays open and typing 'exit' shuts down cleanly.\n  # If false, programs start and the launcher exits immediately.\n  allow_close: true\n\n# ===========================================================================\n#  MODULES — ENABLE / DISABLE INDIVIDUAL FEATURES\n# ===========================================================================\n",
        fields=(
            F(
                path="console.log_level",
                type="number",
                default=1,
                advanced=True,
                min=0,
                max=5,
                help_en="Visibility level: 0 = Hide everything, 1 = Silent (hide console, keep GUI), 2 = Standard (recommended), 3 = Advanced, 4 = Debug, 5 = Override (debugging only).",
                help_de="Sichtbarkeitsstufe: 0 = Alles ausblenden, 1 = Still (Konsole ausblenden, GUI behalten), 2 = Standard (empfohlen), 3 = Erweitert, 4 = Debug, 5 = Override (nur zum Debuggen).",
            ),
            F(
                path="console.visible",
                type="boolean",
                default=True,
                advanced=True,
                help_en="Show or hide the main console window when the tool starts.",
                help_de="Konsolen-Hauptfenster beim Start des Tools anzeigen oder ausblenden.",
            ),
            F(
                path="console.allow_close",
                type="boolean",
                default=True,
                advanced=True,
                help_en='If true, typing "exit" in the console shuts everything down cleanly. If false, the launcher exits immediately after starting programs.',
                help_de='Wenn true, fährt die Eingabe von „exit" in der Konsole alles sauber herunter. Wenn false, beendet sich der Launcher sofort nach dem Start der Programme.',
            ),
        ),
    ),
    ConfigSection(
        key="minecraft_server_api",
        category="Minecraft",
        order=7,
        title_en="Minecraft Server API",
        desc_en="Handles communication between the tool and the Minecraft server. Required for player death/respawn detection.",
        title_de="Minecraft-Server-API",
        desc_de="Übernimmt die Kommunikation zwischen dem Tool und dem Minecraft-Server. Erforderlich für die Spieler-Tod-/Wiederbelebungs-Erkennung.",
        yaml_header="# --- MINECRAFT SERVER API ---\n# Handles communication between the bridge and the Minecraft server.\n# Required for player death/respawn detection, datapack loading, etc.\nminecraft_server_api:\n",
        yaml_body="  api_port: 29187\n  web_server_port: 29188\n  # Pause the TikTok command queue while the tracked player is dead and\n  # resume it on respawn. Disable if a foreign game sends player_death /\n  # player_respawn webhooks that must not affect the Minecraft queue.\n  queue_pause_on_death: true\n",
        fields=(
            F(
                path="minecraft_server_api.api_port",
                type="number",
                default=29187,
                advanced=True,
                min=1,
                max=65535,
                help_en="Port for the internal Minecraft API bridge. Default: 29187.",
                help_de="Port für die interne Minecraft-API-Brücke. Standard: 29187.",
            ),
            F(
                path="minecraft_server_api.web_server_port",
                type="number",
                default=29188,
                advanced=True,
                min=1,
                max=65535,
                help_en="Port for the webhook server that receives Minecraft events. Default: 29188.",
                help_de="Port für den Webhook-Server, der Minecraft-Ereignisse empfängt. Standard: 29188.",
            ),
            F(
                path="minecraft_server_api.queue_pause_on_death",
                type="boolean",
                default=True,
            ),
        ),
    ),
    ConfigSection(
        key="gui",
        category="System",
        order=15,
        title_en="Dashboard",
        desc_en="The graphical user interface is served by the central API server and shown in a window.",
        title_de="Dashboard",
        desc_de="Die grafische Benutzeroberfläche wird vom zentralen API-Server bereitgestellt und in einem Fenster angezeigt.",
        yaml_header="# --- GUI ---\n# The graphical user interface is served by the central API server\n# and displayed in a pywebview window.\n# Set enabled: true to launch the dashboard on startup.\ngui:\n",
        yaml_body="  enabled: true\n",
        fields=(
            F(
                path="gui.enabled",
                type="boolean",
                default=True,
                help_en="Launch the graphical dashboard on startup. If disabled, you can still open it manually.",
                help_de="Startet das grafische Dashboard beim Programmstart. Wenn deaktiviert, kannst du es trotzdem manuell öffnen.",
            ),
        ),
    ),
    ConfigSection(
        key="overlay",
        category="System",
        order=9,
        title_en="Overlay Text",
        desc_en="Overlay subsystem for displaying text messages on stream.",
        title_de="Overlay-Text",
        desc_de="Overlay-Subsystem zur Anzeige von Textnachrichten im Stream.",
        yaml_header="# ===========================================================================\n#  OVERLAY (CORE)\n# ===========================================================================\n# The built-in overlay subsystem displays text messages on stream.\n# It runs as a core component, not a plugin.\noverlay:\n",
        yaml_body='  enabled: true\n\n  # Display mode: overwrite = replace current message; queue = line up messages\n  display_mode: overwrite\n\n  # Fade durations (milliseconds)\n  fade_in: 500\n  fade_out: 500\n\n  # Circuit breaker settings\n  max_fails: 3\n  cooldown: 10\n\n  # Named overlay slots (at least "default" is required)\n  overlays:\n    - name: "default"\n\n  # Theme colours for the overlay windows\n  theme:\n    background: "#00FF00"\n    text: "#ffffff"\n',
        fields=(
            F(
                path="overlay.enabled",
                type="boolean",
                default=True,
                help_en="Enable the built-in text overlay subsystem. When disabled, overlay windows will not open and overlay actions in actions.mca will be skipped.",
                help_de="Aktiviere das eingebaute Text-Overlay-Subsystem. Wenn deaktiviert, werden Overlay-Fenster nicht geöffnet und Overlay-Aktionen in actions.mca übersprungen.",
            ),
            F(
                path="overlay.display_mode",
                type="string",
                default="overwrite",
                options=("overwrite", "queue"),
                help_en="overwrite replaces the current message immediately. queue lines up messages and shows them one after another.",
                help_de="overwrite ersetzt die aktuelle Nachricht sofort. queue reiht Nachrichten auf und zeigt sie nacheinander an.",
            ),
            F(
                path="overlay.fade_in",
                type="number",
                default=500,
                min=0,
                help_en="Fade-in duration in milliseconds. Set to 0 for instant appearance.",
                help_de="Einblenddauer in Millisekunden. 0 für sofortiges Erscheinen.",
            ),
            F(
                path="overlay.fade_out",
                type="number",
                default=500,
                min=0,
                help_en="Fade-out duration in milliseconds. Set to 0 for instant disappearance.",
                help_de="Ausblenddauer in Millisekunden. 0 für sofortiges Verschwinden.",
            ),
            F(
                path="overlay.max_fails",
                type="number",
                default=3,
                min=1,
                help_en="Consecutive failed dispatches before the circuit breaker activates and blocks further messages.",
                help_de="Aufeinanderfolgende fehlgeschlagene Zustellungen, bevor der Schutzschalter auslöst und weitere Nachrichten blockiert.",
            ),
            F(
                path="overlay.cooldown",
                type="number",
                default=10,
                min=0,
                help_en="Seconds to wait after max_fails before allowing new messages again.",
                help_de="Sekunden nach max_fails, bevor neue Nachrichten wieder zugelassen werden.",
            ),
            F(
                path="overlay.overlays",
                type="array",
                help_en='Named overlay slots. Each slot can have its own OBS Browser Source URL. "default" is required and used when no specific overlay is requested.',
                help_de='Benannte Overlay-Slots. Jeder Slot kann eine eigene OBS-Browser-Source-URL haben. „default" ist erforderlich und wird verwendet, wenn kein bestimmtes Overlay angefordert wird.',
                widget="overlay-slots",
                item_schema={"name": "string", "url": "string"},
                sample=[{"name": "default"}],
                default=[{"name": "default"}],
            ),
            F(path="overlay.theme", type="object"),
            F(
                path="overlay.theme.background",
                type="color",
                default="#00FF00",
                help_en="Background colour of the overlay window. Also used as the chroma key colour.",
                help_de="Hintergrundfarbe des Overlay-Fensters. Wird auch als Chroma-Key-Farbe verwendet.",
            ),
            F(
                path="overlay.theme.text",
                type="color",
                default="#ffffff",
                help_en="Text colour shown in the overlay.",
                help_de="Textfarbe, die im Overlay angezeigt wird.",
            ),
        ),
    ),
    ConfigSection(
        key="outbound",
        category="Integration",
        order=23,
        title_en="Outbound",
        desc_en="",
        title_de="Outbound",
        desc_de="",
        widget="outbound",
        yaml_header='# --- OUTBOUND CHANNELS (WEBHOOKS / DISCORD) ---\n# Forwards live events to external HTTP endpoints (e.g. Discord webhooks).\n# Each channel subscribes to event patterns (tiktok.gift, tiktok.*, ...).\n# Formats:\n#   raw     - JSON envelope {"type", "data", "timestamp"}\n#   discord - Discord webhook payload built from a template with\n#             {user}, {type} and any event data placeholder ({comment}, ...)\noutbound:\n',
        yaml_body='  # Master switch for all outbound deliveries.\n  enabled: true\n\n  # Circuit breaker: after max_fails consecutive failed deliveries a\n  # channel pauses for cooldown seconds.\n  max_fails: 3\n  cooldown: 10\n\n  # Additional delivery attempts per message and HTTP timeout in seconds.\n  retries: 1\n  timeout: 5\n\n  channels:\n    - name: "discord-events"\n      url: ""\n      events: ["tiktok.*"]\n      format: "discord"\n      template: "**{user}** triggered *{type}*"\n      enabled: false\n',
        fields=(
            F(
                path="outbound.enabled",
                type="boolean",
                default=True,
                help_en="Master switch for all outbound channels. When disabled, no events are forwarded.",
                help_de="Hauptschalter für alle Outbound-Channels. Wenn deaktiviert, werden keine Events weitergeleitet.",
            ),
            F(
                path="outbound.max_fails",
                type="number",
                default=3,
                min=1,
                help_en="Consecutive failed deliveries before a channel's circuit breaker activates. Same mechanism as the overlay circuit breaker.",
                help_de="Aufeinanderfolgende fehlgeschlagene Zustellungen, bevor der Schutzschalter eines Channels auslöst. Gleicher Mechanismus wie beim Overlay-Schutzschalter.",
            ),
            F(
                path="outbound.cooldown",
                type="number",
                default=10,
                min=0,
                help_en="Seconds a channel pauses after max_fails failed deliveries. Events arriving during the cooldown are dropped.",
                help_de="Sekunden, die ein Channel nach max_fails Fehlzustellungen pausiert. Events während der Pause werden verworfen.",
            ),
            F(
                path="outbound.retries",
                type="number",
                default=1,
                min=0,
                help_en="Extra delivery attempts per message after the first failure (1 second apart). 0 = send exactly once.",
                help_de="Zusätzliche Zustellversuche pro Nachricht nach dem ersten Fehlversuch (jeweils 1 Sekunde Abstand). 0 = genau einmal senden.",
            ),
            F(
                path="outbound.timeout",
                type="number",
                default=5,
                min=1,
                help_en="HTTP timeout in seconds per delivery attempt.",
                help_de="HTTP-Timeout in Sekunden pro Zustellversuch.",
            ),
            F(
                path="outbound.channels",
                type="array",
                help_en="Webhook channels. Each channel POSTs matching events to its URL. Patterns use exact names (tiktok.gift) or wildcards (tiktok.*); * matches everything.",
                help_de="Webhook-Channels. Jeder Channel POSTet passende Events an seine URL. Patterns sind exakte Namen (tiktok.gift) oder Wildcards (tiktok.*); * passt auf alles.",
                widget="outbound-channels",
                item_schema={
                    "name": "string",
                    "url": "string",
                    "events": "array",
                    "format": "string",
                    "template": "string",
                    "enabled": "boolean",
                },
                sample=[
                    {
                        "name": "discord-events",
                        "url": "",
                        "events": ["tiktok.*"],
                        "format": "discord",
                        "template": "**{user}** triggered *{type}*",
                        "enabled": False,
                    }
                ],
                default=[
                    {
                        "name": "discord-events",
                        "url": "",
                        "events": ["tiktok.*"],
                        "format": "discord",
                        "template": "**{user}** triggered *{type}*",
                        "enabled": False,
                    }
                ],
            ),
        ),
    ),
    ConfigSection(
        key="update",
        category="System",
        order=11,
        title_en="Auto-Updater",
        desc_en="Checks for new versions on startup and installs them automatically. Strongly recommended.",
        title_de="Auto-Updater",
        desc_de="Überprüft beim Start auf neue Versionen und installiert sie automatisch. Dringend empfohlen.",
        yaml_header="# --- AUTO-UPDATER ---\n# Checks for new versions on startup and installs them automatically.\n# It is strongly recommended to keep this enabled.\n# You can also check for updates manually via the API:\n#   GET http://localhost:<api.port>/api/v1/updates/check\nupdate:\n",
        yaml_body="  enabled: true\n\n  # When true, updates are installed automatically on startup.\n  # When false, you will be notified in the GUI when an update is\n  # available and can install it manually from the Updates tab.\n  auto_install: true\n\n  # Maximum number of update log files to keep in logs/update_logs/.\n  #  0  = delete all logs after each update\n  #  -1 = never delete logs\n  max_update_logs: 20\n",
        fields=(
            F(
                path="update.enabled",
                type="boolean",
                default=True,
                help_en="Checks for new versions on startup and installs them automatically. It is strongly recommended to keep this enabled.",
                help_de="Überprüft beim Start auf neue Versionen und installiert sie automatisch. Es wird dringend empfohlen, dies aktiviert zu lassen.",
            ),
            F(
                path="update.auto_install",
                type="boolean",
                default=True,
                help_en="When enabled, updates are installed automatically on startup. When disabled, you will be notified in the GUI when an update is available and can install it manually from the Updates tab.",
            ),
            F(
                path="update.max_update_logs",
                type="number",
                default=20,
                help_en="Maximum number of update log files to keep in logs/update_logs/. 0 = delete all after each update. -1 = keep forever.",
                help_de="Maximale Anzahl der Update-Logdateien, die in logs/update_logs/ aufbewahrt werden. 0 = nach jedem Update alle löschen. -1 = für immer behalten.",
            ),
        ),
    ),
    ConfigSection(
        key="plugin_sandbox",
        category="System",
        order=16,
        title_en="Plugin Sandbox",
        desc_en="Restricts plugin subprocess resources to limit the impact of misbehaving or compromised plugins.",
        title_de="Plugin-Sandbox",
        desc_de="Beschränkt Ressourcen von Plugin-Subprozessen, um die Auswirkungen fehlerhafter oder kompromittierter Plugins zu begrenzen.",
        yaml_header='# --- PLUGIN SANDBOX ---\n# Restricts plugin subprocess resources to limit the impact of\n# misbehaving or compromised plugins.\n#\n#   enabled:        true/false to enable sandboxing\n#   profile:        Built-in profile name: "light", "moderate" or "strict".\n#                   When set, it overrides the raw values below. Individual\n#                   plugins can override it via "sandbox_profile" in their\n#                   plugin.json.\n#   max_memory_mb:  Maximum RAM per plugin (Linux direct / Windows job)\n#   max_cpu_time:   Maximum CPU seconds per plugin (Linux only)\n#   max_files:      Maximum open file descriptors (Linux only)\n#   max_processes:  Maximum child processes per plugin (Linux only)\n#   priority_class: Windows process priority (below_normal / idle)\nplugin_sandbox:\n',
        yaml_body='  enabled: false\n  profile: ""\n  max_memory_mb: 512\n  max_cpu_time: 3600\n  max_files: 256\n  max_processes: 32\n  priority_class: "below_normal"\n',
        fields=(
            F(
                path="plugin_sandbox.enabled",
                type="boolean",
                default=False,
                advanced=True,
                help_en="Enable sandboxing to restrict plugin subprocess resources.",
                help_de="Sandboxing aktivieren, um Ressourcen von Plugin-Subprozessen einzuschränken.",
            ),
            F(
                path="plugin_sandbox.profile",
                type="string",
                default="",
                advanced=True,
                options=("", "light", "moderate", "strict"),
                help_en='Built-in preset: "light" (1 GB RAM, no CPU cap), "moderate" (512 MB, 1 h CPU) or "strict" (256 MB, 15 min CPU). When set, it overrides the raw values below. Individual plugins can override it via "sandbox_profile" in their plugin.json.',
                help_de='Built-in-Profil: "light" (1 GB RAM, kein CPU-Limit), "moderate" (512 MB, 1 h CPU) oder "strict" (256 MB, 15 min CPU). Wenn gesetzt, überschreibt es die Rohwerte unten. Einzelne Plugins können es via "sandbox_profile" in ihrer plugin.json überschreiben.',
            ),
            F(
                path="plugin_sandbox.max_memory_mb",
                type="number",
                default=512,
                advanced=True,
                min=1,
                help_en="Maximum RAM per plugin process in megabytes.",
                help_de="Maximaler RAM pro Plugin-Prozess in Megabyte.",
            ),
            F(
                path="plugin_sandbox.max_cpu_time",
                type="number",
                default=3600,
                advanced=True,
                min=0,
                help_en="Maximum CPU seconds per plugin (Linux only).",
                help_de="Maximale CPU-Sekunden pro Plugin (nur Linux).",
            ),
            F(
                path="plugin_sandbox.max_files",
                type="number",
                default=256,
                advanced=True,
                min=1,
                help_en="Maximum open file descriptors per plugin (Linux only).",
                help_de="Maximale offene Dateideskriptoren pro Plugin (nur Linux).",
            ),
            F(
                path="plugin_sandbox.max_processes",
                type="number",
                default=32,
                advanced=True,
                min=1,
                help_en="Maximum child processes per plugin (Linux only).",
                help_de="Maximale Kindprozesse pro Plugin (nur Linux).",
            ),
            F(
                path="plugin_sandbox.priority_class",
                type="string",
                default="below_normal",
                advanced=True,
                options=("below_normal", "idle"),
                help_en="Windows process priority for plugin subprocesses. below_normal reduces impact on the main tool.",
                help_de="Windows-Prozesspriorität für Plugin-Subprozesse. below_normal reduziert die Auswirkungen auf das Haupt-Tool.",
            ),
        ),
    ),
    ConfigSection(
        key="builtins",
        category="System",
        order=22,
        title_en="Builtins",
        desc_en="",
        title_de="Builtins",
        desc_de="",
        yaml_header="# =============================================================================\n#  BUILT-IN SCRIPT ACTIONS\n# =============================================================================\n# Internal $-actions provided by the tool itself (not community hooks).\nbuiltins:\n",
        yaml_body="  random:\n    mode: deny-all\n    triggers:\n      - likes\n      - like_2\n",
        fields=(
            F(path="builtins.random", type="object"),
            F(
                path="builtins.random.mode",
                type="string",
                default="deny-all",
                options=("deny-all", "allow-all"),
                help_en="deny-all means ONLY triggers in the list are eligible for $random. allow-all means ALL triggers are eligible EXCEPT those in the list.",
                help_de="deny-all bedeutet, dass NUR Trigger in der Liste für $random infrage kommen. allow-all bedeutet, dass ALLE Trigger infrage kommen AUSSER den aufgelisteten.",
            ),
            F(
                path="builtins.random.triggers",
                type="array",
                widget="tags",
                tags=("likes", "like_2", "follow", "join", "comment", "gift", "share"),
                sample=["likes", "like_2"],
                help_en='List of trigger names. Which ones are used depends on the mode. Triggers containing "$random" are automatically excluded to prevent infinite recursion.',
                help_de='Liste der Triggernamen. Welche verwendet werden, hängt vom Modus ab. Trigger, die „$random" enthalten, werden automatisch ausgeschlossen, um Endlosrekursion zu verhindern.',
                default=["likes", "like_2"],
            ),
        ),
    ),
    ConfigSection(
        key="instances",
        category="System",
        order=200,
        title_en="Instances",
        desc_en="Legacy multi-instance configuration (read-only compatibility).",
        in_yaml=False,
        fields=(F(path="instances", type="object", advanced=True, readonly=True),),
    ),
)


# ---------------------------------------------------------------------------
# Derived views and validation
# ---------------------------------------------------------------------------

ALL_FIELDS: tuple[ConfigField, ...] = tuple(
    dc_replace(fld, item_schema={"__types__": dict(fld.item_schema)})
    if fld.item_schema and "__types__" not in fld.item_schema
    else fld
    for section in SECTIONS
    for fld in section.fields
)
SECTION_BY_KEY: dict[str, ConfigSection] = {s.key: s for s in SECTIONS}
# Synthesize container fields for object sections lacking an explicit declaration.
_CONTAINER_FIELDS: tuple[ConfigField, ...] = tuple(
    ConfigField(
        path=s.key,
        type="object",
        advanced=s.key in ("config_version", "config_advanced"),
    )
    for s in SECTIONS
    if s.key not in {f.path for f in ALL_FIELDS} and (s.fields or s.yaml_body)
)
ALL_FIELDS: tuple[ConfigField, ...] = ALL_FIELDS + _CONTAINER_FIELDS
FIELD_BY_PATH: dict[str, ConfigField] = {f.path: f for f in ALL_FIELDS}
_ARRAY_INDEX_RE = re.compile(r"\[\d+\]")

_TYPE_MAP: dict[str, type | tuple[type, ...]] = {
    "string": str,
    "password": str,
    "color": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "object": dict,
    "array": list,
}
_JS_TYPE_MAP: dict[str, str] = {
    "string": "text",
    "password": "password",
    "color": "color",
    "integer": "number",
    "number": "number",
    "boolean": "bool",
    "object": "json",
    "array": "array",
}


def _normalize_path(path: str) -> str:
    """Replace concrete array indices with ``[]`` for metadata lookup."""
    return _ARRAY_INDEX_RE.sub("[]", path)


def get_sections() -> tuple[ConfigSection, ...]:
    """Return all declared configuration sections in declaration order."""
    return SECTIONS


def get_section(key: str) -> ConfigSection | None:
    """Return the declared section for ``key`` or ``None``."""
    return SECTION_BY_KEY.get(key)


def get_fields(section: str | None = None) -> tuple[ConfigField, ...]:
    """Return declared fields, optionally restricted to one top-level section."""
    if section is None:
        return ALL_FIELDS
    return tuple(
        f
        for f in ALL_FIELDS
        if f.path == section
        or f.path.startswith(f"{section}.")
        or f.path.startswith(f"{section}[")
    )


def get_field(path: str) -> ConfigField | None:
    """Look up a field by dotted path, tolerating concrete array indices."""
    found = FIELD_BY_PATH.get(path)
    if found is not None:
        return found
    return FIELD_BY_PATH.get(_normalize_path(path))


def _set_nested(target: dict[str, Any], parts: list[str], value: Any) -> None:
    """Assign ``value`` into ``target`` following ``parts``."""
    node = target
    for part in parts[:-1]:
        nxt = node.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            node[part] = nxt
        node = nxt
    node[parts[-1]] = value


def get_config_defaults() -> dict[str, Any]:
    """Build the complete default configuration dictionary from field declarations."""
    result: dict[str, Any] = {}
    for fld in ALL_FIELDS:
        if fld.default is None or "[]." in fld.path:
            continue
        _set_nested(result, fld.path.split("."), fld.default)
    return result


def get_secret_paths() -> tuple[str, ...]:
    """Return dotted paths of fields declared as secrets."""
    return tuple(f.path for f in ALL_FIELDS if f.secret)


def get_top_level_types() -> dict[str, type | tuple[type, ...]]:
    """Return top-level key types for :func:`core.validation_framework.validate_config_schema`."""
    types: dict[str, type | tuple[type, ...]] = {}
    for section in SECTIONS:
        section_field = FIELD_BY_PATH.get(section.key)
        if section_field is not None:
            types[section.key] = _TYPE_MAP.get(section_field.type, object)
        elif section.fields or section.yaml_body:
            types[section.key] = dict
    # Backward-compatible legacy section read by main.py.
    types.setdefault("instances", dict)
    return types


def _field_to_dict(fld: ConfigField) -> dict[str, Any]:
    """Serialize a :class:`ConfigField` to a JSON-compatible dict."""
    return {
        "path": fld.path,
        "type": fld.type,
        "default": fld.default,
        "required": fld.required,
        "secret": fld.secret,
        "advanced": fld.advanced,
        "readonly": fld.readonly,
        "category": "",
        "help_en": fld.help_en,
        "help_de": fld.help_de,
        "label_en": fld.label_en,
        "label_de": fld.label_de,
        "widget": fld.widget,
        "options": list(fld.options),
        "min": fld.min,
        "max": fld.max,
        "pattern": fld.pattern,
        "pattern_message_en": fld.pattern_message_en,
        "pattern_message_de": fld.pattern_message_de,
        "forbidden": list(fld.forbidden),
        "forbidden_message_en": fld.forbidden_message_en,
        "forbidden_message_de": fld.forbidden_message_de,
        "tags": list(fld.tags),
        "item_schema": fld.item_schema,
        "sample": fld.sample,
    }


def _section_to_dict(sec: ConfigSection) -> dict[str, Any]:
    """Serialize a :class:`ConfigSection` to a JSON-compatible dict."""
    return {
        "key": sec.key,
        "category": sec.category,
        "order": sec.order,
        "title_en": sec.title_en,
        "title_de": sec.title_de,
        "desc_en": sec.desc_en,
        "desc_de": sec.desc_de,
        "widget": sec.widget,
        "in_yaml": sec.in_yaml,
    }


def get_config_schema_payload() -> dict[str, Any]:
    """Return the full schema exposed by ``GET /api/v1/config/schema``."""
    return {
        "config_version": str(get_config_defaults().get("config_version", "1.2")),
        "categories": list(CATEGORIES),
        "category_labels_de": CATEGORY_LABELS_DE,
        "sections": [_section_to_dict(s) for s in SECTIONS],
        "fields": [_field_to_dict(f) for f in ALL_FIELDS],
        "secret_paths": list(get_secret_paths()),
    }


def get_gui_schema_payload() -> dict[str, Any]:
    """Return the derived payload embedded in ``app-65-config-schema.js``.

    Section ``order`` values must follow the flattened ``CATEGORIES`` sequence
    so the settings sidebar and the rendered section cards stay in the same
    order (enforced by ``tests/test_core/test_config_schema.py``).
    """
    visible_sections = [
        s
        for s in SECTIONS
        if s.in_yaml and s.key not in ("config_version", "config_advanced")
    ]
    visible_sections.sort(key=lambda s: (s.order, SECTIONS.index(s)))
    order = [s.key for s in visible_sections]
    categories: dict[str, list[str]] = {cat: [] for cat in CATEGORIES}
    for sec in visible_sections:
        categories.setdefault(sec.category, []).append(sec.key)
    return {
        "categories": categories,
        "category_labels_de": CATEGORY_LABELS_DE,
        "section_order": order,
        "sections": [_section_to_dict(s) for s in SECTIONS],
        "fields": [_field_to_dict(f) for f in ALL_FIELDS],
    }


def _check_value(
    fld: ConfigField, value: Any, path: str, *, strict: bool = False
) -> None:
    """Validate a single declared field value against its constraints."""
    # Unquoted YAML versions parse as float while normalize_config_version
    # returns a string; both forms are valid on disk and in memory.
    if path == "config_version":
        expected: type | tuple[type, ...] | None = (str, int, float)
    else:
        expected = _TYPE_MAP.get(fld.type)
    if expected is not None:
        # bool is a subclass of int in Python; reject bools for numeric fields.
        if fld.type in ("integer", "number") and isinstance(value, bool):
            raise TypeError(f"{path} must be {fld.type}")
        if not isinstance(value, expected):
            raise TypeError(f"{path} must be {fld.type}")
    # required/forbidden mark values the user must finish configuring in the GUI;
    # the shipped template intentionally contains those placeholders.
    if (
        strict
        and fld.required
        and (value is None or (isinstance(value, str) and not value.strip()))
    ):
        raise ValueError(f"{path} is required")
    if strict and fld.forbidden and value in fld.forbidden:
        raise ValueError(fld.forbidden_message_en or f"{path} has a forbidden value")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if fld.min is not None and value < fld.min:
            raise ValueError(f"{path} must be >= {fld.min}")
        if fld.max is not None and value > fld.max:
            raise ValueError(f"{path} must be <= {fld.max}")
    if isinstance(value, str):
        if fld.pattern and not re.search(fld.pattern, value):
            raise ValueError(fld.pattern_message_en or f"{path} has an invalid format")
        if fld.options and value not in fld.options:
            raise ValueError(f"{path} must be one of {', '.join(fld.options)}")
    if isinstance(value, list) and fld.item_schema:
        item_types = fld.item_schema.get("__types__", {})
        for idx, item in enumerate(value):
            if isinstance(item, dict):
                for sub_key, sub_val in item.items():
                    sub_type = item_types.get(sub_key)
                    py_type = _TYPE_MAP.get(sub_type) if sub_type else None
                    if py_type and not isinstance(sub_val, py_type):
                        raise TypeError(f"{path}[{idx}].{sub_key} must be {sub_type}")


def _iter_section_entries(
    data: dict[str, Any], prefix: str = ""
) -> list[tuple[str, str, Any]]:
    """Yield ``(path, key, value)`` triples for scalar and nested config entries."""
    entries: list[tuple[str, str, Any]] = []
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        entries.append((path, key, value))
    return entries


def validate_config_data(
    data: dict[str, Any],
    path: str = "",
    *,
    strict: bool = False,
    warn_unknown: bool = True,
) -> None:
    """Validate a configuration mapping against the schema declarations.

    Args:
        data: Configuration mapping to validate.
        path: Dotted prefix used in error messages during recursion.
        strict: Enforce ``required`` and ``forbidden`` GUI constraints too.
        warn_unknown: Log a warning for keys not declared in the schema.

    Raises:
        TypeError: If a declared key has the wrong value type.
        ValueError: If a declared key violates a validation constraint.
    """
    if not isinstance(data, dict):
        raise TypeError(
            f"{path.rstrip('.')} must be dict" if path else "config must be dict"
        )
    for key, value in data.items():
        full_path = f"{path}{key}"
        fld = get_field(full_path)
        if fld is not None:
            if fld.type == "object":
                if not isinstance(value, dict):
                    raise TypeError(f"{full_path} must be dict")
                for sub_key, _, sub_val in _iter_section_entries(value, full_path):
                    sub_fld = get_field(sub_key)
                    if sub_fld is not None:
                        validate_config_data(
                            {sub_key: sub_val},
                            "",
                            strict=strict,
                            warn_unknown=warn_unknown,
                        )
                    elif warn_unknown:
                        logger.warning("Unknown configuration key: %s", sub_key)
            else:
                _check_value(fld, value, full_path, strict=strict)
        elif isinstance(value, dict):
            # Nested object without explicit declarations: still check nested known fields.
            for sub_key, _, sub_val in _iter_section_entries(value, full_path):
                sub_fld = get_field(sub_key)
                if sub_fld is not None:
                    validate_config_data(
                        {sub_key: sub_val}, "", strict=strict, warn_unknown=warn_unknown
                    )
                elif warn_unknown:
                    logger.warning("Unknown configuration key: %s", sub_key)
        elif warn_unknown:
            # Unrecognized keys are preserved for forward compatibility (warning only).
            logger.warning("Unknown configuration key: %s", full_path)


def render_config_yaml() -> str:
    """Render ``defaults/config.yaml`` from the schema's YAML declarations."""
    return (
        CONFIG_FILE_HEADER
        + "\n".join(s.yaml_header + s.yaml_body for s in SECTIONS if s.in_yaml)
    ).rstrip("\n")


def _js_value(value: Any) -> str:
    """Serialize a Python value into JavaScript source, reviving regex patterns."""
    return json.dumps(value, ensure_ascii=False, indent=2)


def render_gui_schema_js() -> str:
    """Generate ``templates/gui/js/app-65-config-schema.js`` from the schema.

    The generated module exports ``CORE_CONFIG_SCHEMA`` plus the legacy
    constants and helpers consumed by ``app-70-config-editor.js`` and tests.
    """
    payload = get_gui_schema_payload()
    sections = payload["sections"]
    fields = payload["fields"]
    order = payload["section_order"]
    categories = payload["categories"]
    cat_labels_de = payload["category_labels_de"]
    section_meta = {
        s["key"]: {"title": s["title_en"], "desc": s["desc_en"]}
        for s in sections
        if s["key"] != "instances"
    }
    section_meta_de = {
        s["key"]: {"title": s["title_de"], "desc": s["desc_de"]}
        for s in sections
        if s["key"] != "instances"
    }
    help_en: dict[str, str] = {}
    help_de: dict[str, str] = {}
    field_meta: dict[str, dict[str, Any]] = {}
    for s in sections:
        if s["desc_en"] and s["key"] not in ("config_version", "config_advanced"):
            help_en.setdefault(s["key"], s["desc_en"])
        if s["desc_de"] and s["key"] not in ("config_version", "config_advanced"):
            help_de.setdefault(s["key"], s["desc_de"])
    for f in fields:
        if f["help_en"]:
            help_en[f["path"]] = f["help_en"]
        if f["help_de"]:
            help_de[f["path"]] = f["help_de"]
        meta: dict[str, Any] = {
            "basic": not f["advanced"],
            "type": _JS_TYPE_MAP.get(f["type"], "text"),
        }
        if f["required"]:
            meta["required"] = True
        if f["readonly"]:
            meta["readonly"] = True
        if f["min"] is not None:
            meta["min"] = f["min"]
        if f["max"] is not None:
            meta["max"] = f["max"]
        if f["pattern"]:
            meta["pattern"] = f"REGEX:{f['pattern']}"
        if f["options"]:
            meta["options"] = list(f["options"])
        field_meta[f["path"]] = meta
        if f["item_schema"]:
            for sub_key, sub_type in f["item_schema"].get("__types__", {}).items():
                field_meta[f"{f['path']}[].{sub_key}"] = {
                    "basic": True,
                    "type": _JS_TYPE_MAP.get(sub_type, "text"),
                }
    lines = [
        "/** Generated from src/core/config_schema.py by `python build.py docs` — do not edit. */",
        "",
        f"const CORE_CONFIG_SCHEMA = {_js_value(payload)};",
        "",
        f"const SECTION_ORDER = {_js_value(order)};",
        f"const CATEGORIES = {_js_value(categories)};",
        f"const SECTION_META = {_js_value(section_meta)};",
        f"const SECTION_META_DE = {_js_value(section_meta_de)};",
        f"const CATEGORY_LABELS_DE = {_js_value(cat_labels_de)};",
        f"const HELP_TEXT = {_js_value(help_en)};",
        f"const HELP_TEXT_DE = {_js_value(help_de)};",
        "",
        "const FIELD_META = {};",
        "for (const [path, meta] of Object.entries(" + _js_value(field_meta) + ")) {",
        "  const copy = { ...meta };",
        "  if (typeof copy.pattern === 'string' && copy.pattern.startsWith('REGEX:')) {",
        "    copy.pattern = new RegExp(copy.pattern.slice(6));",
        "  }",
        "  FIELD_META[path] = copy;",
        "}",
        "",
        "/** Normalize concrete array indices in a config path for metadata lookup. */",
        "function _normalizeEditorPath(path) {",
        "  return String(path || '').replace(/\\[\\d+\\]/g, '[]');",
        "}",
        "",
        "/** Return whether the settings editor is currently in German. */",
        "function _editorLangIsDe() {",
        "  return typeof I18N !== 'undefined' && I18N.lang && I18N.lang() === 'de';",
        "}",
        "",
        "/** Return field metadata for a config path. */",
        "function getMeta(path) {",
        "  return FIELD_META[_normalizeEditorPath(path)] || { basic: false, type: 'text' };",
        "}",
        "",
        "/** Return localized help text for a config path. */",
        "function getHelp(path) {",
        "  const key = HELP_TEXT[path] ? path : _normalizeEditorPath(path);",
        "  const en = HELP_TEXT[key];",
        "  if (!en) return '';",
        "  if (_editorLangIsDe() && HELP_TEXT_DE[key]) return HELP_TEXT_DE[key];",
        "  return en;",
        "}",
        "",
        "/** Return localized section title and description. */",
        "function sectionMeta(key) {",
        "  const en = SECTION_META[key] || null;",
        "  if (!_editorLangIsDe() || !en) return en;",
        "  return SECTION_META_DE[key] || en;",
        "}",
        "",
        "/** Return the localized label for a settings category. */",
        "function categoryLabel(category) {",
        "  return _editorLangIsDe() ? (CATEGORY_LABELS_DE[category] || category) : category;",
        "}",
        "",
    ]
    return "\n".join(lines)
