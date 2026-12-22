"""The launchd job that runs one collect pass a minute."""
from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .exchange import MailboxError, home, private_dir, root

LABEL = "local.assistant-mailbox"
SOURCE = Path(__file__).resolve().parents[1]


def plist_path() -> Path:
    return home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _python() -> str:
    """A path that survives a Homebrew upgrade, when there is one."""
    stable = "/opt/homebrew/bin/python3"
    return stable if os.access(stable, os.X_OK) else sys.executable


def _copy_app() -> Path:
    """The job runs its own copy: a plugin update deletes or moves the cached one."""
    app = root() / "app"
    fresh = Path(tempfile.mkdtemp(prefix=".app-", dir=private_dir(root())))
    for name in ("assistant_mailbox", "bin"):
        shutil.copytree(SOURCE / name, fresh / name, ignore=shutil.ignore_patterns("__pycache__"))
    old = root() / ".app-old"
    shutil.rmtree(old, ignore_errors=True)
    if app.exists():
        app.rename(old)
    fresh.rename(app)
    shutil.rmtree(old, ignore_errors=True)
    return app


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def install() -> dict:
    if sys.platform != "darwin":
        raise MailboxError("The assistant's machine must be a Mac. Other machines only send, and need no service")
    if SOURCE == (root() / "app").resolve():
        raise MailboxError("Run install from the plugin, not from the installed copy")
    app, path, domain = _copy_app(), plist_path(), f"gui/{os.getuid()}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps({
        "Label": LABEL, "RunAtLoad": True, "StartInterval": 60, "Umask": 0o77,
        "ProgramArguments": [_python(), "-B", str(app / "bin" / "assistant-mailbox.py"), "collect"],
        "StandardOutPath": "/dev/null", "StandardErrorPath": str(root() / "collector.err"),
    }))
    _launchctl("bootout", f"{domain}/{LABEL}")
    for _ in range(20):  # bootout returns before a running pass has gone
        done = _launchctl("bootstrap", domain, str(path))
        if done.returncode == 0:
            break
        time.sleep(0.5)
    if done.returncode:
        raise MailboxError(f"launchctl bootstrap failed: {done.stderr.strip()}")
    return {"installed": str(path), "app": str(app)}


def uninstall() -> dict:
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    plist_path().unlink(missing_ok=True)
    shutil.rmtree(root() / "app", ignore_errors=True)
    return {"removed": str(plist_path()), "kept": str(root())}
