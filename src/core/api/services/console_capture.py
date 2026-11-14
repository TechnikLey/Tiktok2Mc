"""Tails a Minecraft server log and publishes new lines to the event bus."""

import asyncio
import logging
import time
from pathlib import Path

from core.api.eventbus import event_bus

log = logging.getLogger(__name__)


class ConsoleCapture:
    """Tails ``logs/latest.log`` from a Minecraft server directory.

    Publishes each new line as a ``server.console`` event on the EventBus
    so it reaches the GUI console terminal via SSE.
    """

    def __init__(self, instance_id: str, server_dir: Path) -> None:
        """Create a capture for one instance without starting it.

        Args:
            instance_id: Instance identifier included in published events.
            server_dir: Server directory containing ``logs/latest.log``."""

        self.instance_id = instance_id
        self._log_path = server_dir / "logs" / "latest.log"
        self._task: asyncio.Task | None = None
        self._running = False

    async def start(self) -> None:
        """Start the background tail task if it is not already running."""
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run())
        log.info(
            "ConsoleCapture started for '%s' — watching %s",
            self.instance_id,
            self._log_path,
        )

    async def stop(self) -> None:
        """Stop and await the tail task, ignoring cancellation."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        log.info("ConsoleCapture stopped for '%s'", self.instance_id)

    async def _run(self) -> None:
        """Tail the log forever, restarting after unexpected errors.

        A five-second delay prevents a tight restart loop when the log cannot be
        read. Cancellation exits the loop cleanly."""

        while self._running:
            try:
                await self._tail()
            except asyncio.CancelledError:
                break
            except (
                Exception
            ):  # capture loop must survive individual failures and restart
                log.exception(
                    "ConsoleCapture error for '%s', restarting in 5s", self.instance_id
                )
                await asyncio.sleep(5)

    async def _tail(self) -> None:
        # Wait for the log file to exist
        """Follow new lines and publish each one to the event bus.

        Waits for the log file to appear, starts at the current end so existing
        history is not replayed, and returns when the file is rotated or
        truncated so :meth:`_run` can reopen it. Log rotation is detected through
        the inode where available; on Windows the path check is used instead.

        Reads are strictly non-blocking: the file is only read once its size grew,
        so no worker thread can stay stuck in ``readline()`` after the server
        stops writing.  A blocked executor thread would otherwise keep the whole
        process alive during shutdown, because ``asyncio.run()`` waits for the
        default executor without a timeout.  The file handle is always closed."""

        while self._running and not self._log_path.exists():
            await asyncio.sleep(2)

        if not self._running:
            return

        # `inode` tracking for log rotation detection (POSIX only).
        # On Windows the file identity is tracked via the open handle
        # so rotation is detected by checking if the path still exists.
        inode = self._get_inode()

        f = await asyncio.to_thread(open, self._log_path, "rb")
        try:
            await asyncio.to_thread(f.seek, 0, 2)  # start at end, only new lines
            pending = ""
            while self._running:
                # Check for log rotation before reading.
                if not self._log_path.exists() or self._get_inode() != inode:
                    log.info("Log file rotated for '%s', reopening", self.instance_id)
                    break
                try:
                    size = self._log_path.stat().st_size
                except OSError:
                    await asyncio.sleep(0.1)
                    continue
                pos = f.tell()
                if pos > size:
                    # Truncated in place (server restarted without rotation).
                    await asyncio.to_thread(f.seek, 0)
                    pending = ""
                    continue
                if pos < size:
                    chunk = await asyncio.to_thread(f.read, size - pos)
                    if chunk:
                        pending += chunk.decode("utf-8", errors="replace")
                        *lines, pending = pending.split("\n")
                        for raw in lines:
                            line = raw.rstrip("\r")
                            if line:
                                await event_bus.publish(
                                    "server.console",
                                    {
                                        "line": line,
                                        "timestamp": time.time(),
                                        "instance_id": self.instance_id,
                                    },
                                )
                    continue
                await asyncio.sleep(0.1)
        finally:
            await asyncio.to_thread(f.close)

    def _get_inode(self) -> int:
        """Return the log file's inode, or ``0`` when unavailable.

        Windows and errors while statting fall back to ``0``, which still works
        with the path-existence check."""

        try:
            return self._log_path.stat().st_ino
        except (OSError, AttributeError):
            return 0


# ---------------------------------------------------------------------------
# Per-instance manager
# ---------------------------------------------------------------------------

_captures: dict[str, ConsoleCapture] = {}


def start_instance_capture(instance_id: str, server_dir: Path) -> ConsoleCapture:
    """Start (or restart) console capture for a server instance."""
    stop_instance_capture(instance_id)
    cap = ConsoleCapture(instance_id, server_dir)
    _captures[instance_id] = cap
    # Schedule start on the running event loop if available,
    # otherwise the caller must await cap.start() manually.
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(cap.start())
    except RuntimeError:
        pass
    return cap


def stop_instance_capture(instance_id: str) -> None:
    """Stop console capture for a server instance."""
    cap = _captures.pop(instance_id, None)
    if cap is not None:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(cap.stop())
        except RuntimeError:
            pass


def get_instance_capture(instance_id: str) -> ConsoleCapture | None:
    """Return the active capture for an instance, or ``None``."""
    return _captures.get(instance_id)


# ---------------------------------------------------------------------------
# Legacy single-capture helpers (kept for API lifespan compat)
# ---------------------------------------------------------------------------

_console_capture: ConsoleCapture | None = None


def get_console_capture() -> ConsoleCapture | None:
    """Return the legacy default-instance capture, or ``None``."""
    return _console_capture


def init_console_capture(server_dir: Path) -> ConsoleCapture:
    """Create the legacy default-instance capture without starting it."""
    global _console_capture
    _console_capture = ConsoleCapture("default", server_dir)
    return _console_capture
