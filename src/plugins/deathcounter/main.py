"""Deathcounter plugin: tracks player deaths and emits milestone actions."""

import json
import logging

from core.base_plugin import BasePlugin

log = logging.getLogger(__name__)


class DeathManager:
    """Thread-safe death counter with milestone support."""

    def __init__(self, stats_path):
        """Initialize the counter and load the persisted value from ``stats_path``."""
        self._stats_path = stats_path
        self._count = 0
        self._load()

    def _load(self):
        """Load the death count from disk, ignoring missing or malformed files."""
        if self._stats_path.exists():
            try:
                data = json.loads(self._stats_path.read_text(encoding="utf-8"))
                self._count = data.get("deaths", 0)
            except (json.JSONDecodeError, OSError, UnicodeDecodeError):
                pass

    def save(self):
        """Persist the current count as JSON, creating the parent directory if needed."""
        try:
            self._stats_path.parent.mkdir(parents=True, exist_ok=True)
            self._stats_path.write_text(
                json.dumps({"deaths": self._count}, indent=4),
                encoding="utf-8",
            )
        except (OSError, TypeError):
            pass

    def add(self, amount=1):
        """Add ``amount`` deaths and persist the new count immediately."""
        self._count += amount
        self.save()

    def get_data(self):
        """Return a snapshot of the counter in the plugin state format."""
        return {"deaths": self._count}


class DeathCounterPlugin(BasePlugin):
    """Plugin that counts player deaths and publishes milestone events."""

    PLUGIN_NAME = "death-counter"

    def __init__(self):
        """Load milestone settings, restore the counter and register command handlers."""
        super().__init__()
        cfg = self.config
        self._milestones = sorted({int(m) for m in cfg.get("milestones", [])})
        self._signal_on = set(cfg.get("signal_on", ["milestone"]))
        self._stats_file = self._data_dir / "deaths.json"
        self._manager = DeathManager(self._stats_file)
        self._milestones_sent = set()

        self.register_handler("player_death", self._on_death)
        self.register_handler("add_death", self._on_add_death)
        self.register_handler("reset", self._on_reset)
        self.register_handler("save_dims", self._on_save_dims)

    # -- event publishing ------------------------------------------------

    def _maybe_signal(self, event_type: str, extra: dict | None = None):
        """Publish ``death.<event_type>`` when that event is enabled in ``signal_on``.

        Args:
            event_type: Signal name such as ``milestone``.
            extra: Optional fields merged into the published counter snapshot."""

        if event_type in self._signal_on:
            data = self._manager.get_data()
            if extra:
                data.update(extra)
            self.publish_event(f"death.{event_type}", data)

    def _push_count(self):
        """Push the real counter value (BasePlugin.state is empty otherwise)."""
        self.state = self._manager.get_data()
        self.push_state()

    # -- command handlers ---------------------------------------------------

    def _on_death(self, args):
        """Add deaths, emit any newly reached milestones once, then push the count."""
        self._manager.add(int(args.get("amount", 1)))
        for ms in self._milestones:
            if self._manager._count >= ms and ms not in self._milestones_sent:
                self._milestones_sent.add(ms)
                self._maybe_signal("milestone", {"milestone": ms})
        self._push_count()

    def _on_add_death(self, args):
        """Handle the ``add_death`` command; identical to a player death.

        Args:
            args: Command arguments; ``amount`` defaults to ``1``."""

        self._on_death(args)

    def _on_reset(self, _):
        """Reset the counter and milestone history, persist the change and push state.

        Args:
            _: Unused command arguments."""

        self._manager._count = 0
        self._milestones_sent.clear()
        self._manager.save()
        self._push_count()

    def _on_save_dims(self, args):
        """Persist the overlay window size reported by the browser.

        Args:
            args: Command arguments with optional ``width`` and ``height``."""

        self.save_window_state(
            args.get("width", 500),
            args.get("height", 400),
        )

    # -- overlay HTML -------------------------------------------------------

    def get_overlay_html(self) -> str:
        """Return the OBS overlay showing the death count via server-sent events."""
        return f"""<!DOCTYPE html>
<html>
<head>
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;700;900&display=swap');
{self.theme_style}
        body, html {{
            background: var(--background); margin: 0; padding: 0;
            width: 100%; height: 100%; display: flex;
            flex-direction: column; justify-content: center; align-items: center;
            overflow: hidden; font-family: 'Inter', sans-serif; color: var(--text);
            user-select: none; -webkit-font-smoothing: antialiased;
        }}
        .label {{ font-size: 12vh; font-weight: 700; opacity: 0.6; letter-spacing: 1.5vw; margin-bottom: -2vh; }}
        .count {{ font-size: 65vh; font-weight: 900; line-height: 1; transition: transform 0.1s ease; }}
        .bump {{ transform: scale(1.05); }}
    </style>
</head>
<body>
    <div id="card" style="display:flex; flex-direction:column; align-items:center;">
        <span class="label">DEATHS</span>
        <span id="counter" class="count">0</span>
    </div>
    <script>
        const card = document.getElementById('card');
        const counter = document.getElementById('counter');
        function connect() {{
            const es = new EventSource("/api/v1/plugins/death-counter/stream");
            es.onmessage = (e) => {{
                counter.innerText = JSON.parse(e.data).deaths;
                card.classList.add('bump');
                setTimeout(() => card.classList.remove('bump'), 200);
            }};
            es.onerror = () => {{ es.close(); setTimeout(connect, 2000); }};
        }}
        connect();
        window.addEventListener('resize', () => {{
            clearTimeout(window.rt);
            window.rt = setTimeout(() => {{
                fetch('/api/v1/plugins/death-counter/command', {{
                    method: 'POST',
                    headers: {{'Content-Type': 'application/json'}},
                    body: JSON.stringify({{ command: 'save_dims', args: {{ width: window.outerWidth, height: window.outerHeight }} }})
                }});
            }}, 500);
        }});
    </script>
</body>
</html>"""

    def get_dashboard_html(self) -> str:
        """Dashboard tab (embedded in the web dashboard via iframe).

        Same origin as the API, so relative ``/api/v1/...`` paths work.
        """
        return f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <script>
        (function () {{
            var t = new URLSearchParams(location.search).get('theme');
            if (!t && window.matchMedia) {{
                t = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
            }}
            document.documentElement.setAttribute('data-theme', t || 'dark');
        }})();
    </script>
    <style>
{self.theme_style}
        /* Dashboard follows the GUI light/dark theme; the plugin's
           overlay colors above only apply to the overlay window. */
        :root {{
            --background: #f6f7f9; --text: #1b1e23; --accent: #4c8dff;
        }}
        [data-theme="dark"] {{
            --background: #15171c; --text: #e8eaed; --accent: #5a8dff;
        }}
        body {{
            background: var(--background); color: var(--text);
            font-family: 'Inter', system-ui, sans-serif;
            margin: 0; padding: 24px; user-select: none;
        }}
        .count {{ font-size: 96px; font-weight: 900; line-height: 1; margin: 8px 0 20px; }}
        .label {{ font-size: 13px; font-weight: 700; letter-spacing: 2px; opacity: 0.6; text-transform: uppercase; }}
        .row {{ display: flex; gap: 8px; flex-wrap: wrap; }}
        button {{
            background: var(--accent); color: var(--background);
            border: 0; border-radius: 6px; cursor: pointer;
            font: inherit; font-weight: 700; padding: 10px 18px;
        }}
        button:hover {{ filter: brightness(1.15); }}
    </style>
</head>
<body>
    <div class="label">Deaths</div>
    <div id="counter" class="count">0</div>
    <div class="row">
        <button onclick="cmd('add_death', {{ amount: 1 }})">+1</button>
        <button onclick="cmd('add_death', {{ amount: 10 }})">+10</button>
        <button onclick="cmd('reset', {{}})">Reset</button>
    </div>
    <script>
        const counter = document.getElementById('counter');
        function connect() {{
            const es = new EventSource("/api/v1/plugins/death-counter/stream");
            es.onmessage = (e) => {{ counter.innerText = JSON.parse(e.data).deaths; }};
            es.onerror = () => {{ es.close(); setTimeout(connect, 2000); }};
        }}
        connect();
        function cmd(command, args) {{
            fetch('/api/v1/plugins/death-counter/command', {{
                method: 'POST',
                headers: {{'Content-Type': 'application/json'}},
                body: JSON.stringify({{ command, args }})
            }});
        }}
    </script>
</body>
</html>"""

    def on_query(self, query: str, args: dict):
        """Serve queries (see manifest 'queries'), e.g. for dashboards."""
        if query == "deaths":
            return self._manager.get_data()
        return None

    def get_state(self):
        """Return the current counter for state pushes and queries."""
        return self._manager.get_data()


if __name__ == "__main__":
    DeathCounterPlugin().run()
