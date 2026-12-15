"""Answer ssh/sudo password prompts without a terminal, so SSH stays on the backend.

How it works (same idea as KineticAI.Humanoid's KINETIC_ASKPASS):
  * We run a tiny unix-socket server here holding the password in memory.
  * We write a one-shot helper script and point ssh's SSH_ASKPASS at it, with
    SSH_ASKPASS_REQUIRE=force and no controlling tty (setsid), so ssh calls the
    helper instead of prompting on a terminal.
  * The helper connects to the socket, sends the prompt text, and prints whatever
    the server returns. The server returns the password (or an empty line + exit 1
    to cancel), and can log each prompt so the UI can show "asked for password".

The password is never written to disk and never placed on a command line.
"""
from __future__ import annotations

import os
import socket
import tempfile
import threading
from pathlib import Path
from typing import Callable, Optional

_HELPER_SRC = r'''#!/usr/bin/env python3
import os, socket, sys
prompt = sys.argv[1] if len(sys.argv) > 1 else "Password:"
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
try:
    s.connect(os.environ["UNLEASH_ASKPASS"])
    s.sendall(prompt.encode("utf-8", "replace"))
    s.shutdown(socket.SHUT_WR)
    data = b""
    while True:
        chunk = s.recv(4096)
        if not chunk:
            break
        data += chunk
finally:
    s.close()
if data == b"\x00CANCEL\x00":
    sys.exit(1)
sys.stdout.write(data.decode("utf-8", "replace"))
'''


class AskpassServer:
    """Hands the password to ssh on demand. Start once; stop on shutdown."""

    def __init__(self, get_password: Callable[[], Optional[str]],
                 on_prompt: Optional[Callable[[str], None]] = None):
        self._get_password = get_password
        self._on_prompt = on_prompt
        self._dir = Path(tempfile.mkdtemp(prefix="unleash-askpass-"))
        self.sock_path = str(self._dir / "sock")
        self.helper_path = str(self._dir / "askpass-helper.py")
        self._srv: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = False

    def start(self) -> None:
        helper = Path(self.helper_path)
        helper.write_text(_HELPER_SRC)
        helper.chmod(0o700)
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._srv.bind(self.sock_path)
        os.chmod(self.sock_path, 0o600)
        self._srv.listen(8)
        self._srv.settimeout(0.5)
        self._thread = threading.Thread(target=self._serve, daemon=True,
                                        name="unleash-askpass")
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop and self._srv is not None:
            try:
                conn, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                try:
                    prompt = conn.recv(4096).decode("utf-8", "replace")
                    if self._on_prompt:
                        try:
                            self._on_prompt(prompt)
                        except Exception:
                            pass
                    pw = self._get_password()
                    conn.sendall(b"\x00CANCEL\x00" if pw is None else pw.encode("utf-8"))
                except OSError:
                    pass

    def env(self) -> dict:
        """Environment additions that make ssh use our helper."""
        return {
            "UNLEASH_ASKPASS": self.sock_path,
            "SSH_ASKPASS": self.helper_path,
            "SSH_ASKPASS_REQUIRE": "force",
            # Some ssh builds still check DISPLAY before using SSH_ASKPASS.
            "DISPLAY": os.environ.get("DISPLAY", ":0"),
        }

    def stop(self) -> None:
        self._stop = True
        if self._srv is not None:
            try:
                self._srv.close()
            except OSError:
                pass
            self._srv = None
        try:
            for p in (self.sock_path, self.helper_path):
                if os.path.exists(p):
                    os.remove(p)
            os.rmdir(self._dir)
        except OSError:
            pass
