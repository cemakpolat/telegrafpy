"""Receives UDP messages in a thread of its own, so that none are lost between two reads"""
import logging
import socket
import threading
import time
from collections import deque
from contextlib import suppress
from typing import List, Tuple

MAX_WAITING = 100_000  # messages between two reads


class UdpReceiver:
    def __init__(self, host: str, port: int, max_message: int = 65535):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.sock.bind((host, port))
        except (OSError, OverflowError):
            self.sock.close()
            raise
        with suppress(OSError):  # the system may allow less
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
        self.max_message = max_message
        self.lost = 0
        self.error = None
        self._closing = False
        self._waiting = deque()
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"udp-{port}")
        self._thread.start()

    def _run(self):
        while not self._closing:
            try:
                data, address = self.sock.recvfrom(self.max_message)
            except OSError as e:
                self.error = None if self._closing else e
                return
            if self._closing:
                return
            if len(self._waiting) < MAX_WAITING:
                self._waiting.append((data, address, round(time.time(), 6)))
            else:
                self.lost += 1

    def read(self) -> List[Tuple[bytes, tuple, float]]:
        """What arrived since the last read: message, sender, time"""
        if self.error and not self._waiting:
            raise self.error
        return [self._waiting.popleft() for _ in range(len(self._waiting))]

    def take_lost(self) -> int:
        lost, self.lost = self.lost, 0
        return lost

    def fileno(self) -> int:
        return self.sock.fileno()

    def close(self):
        """Release the port. An empty message wakes the thread, which would keep the port busy."""
        if self.sock.fileno() == -1:
            return
        self._closing = True
        with suppress(OSError):
            host, port = self.sock.getsockname()
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.sendto(b"", ("127.0.0.1" if host == "0.0.0.0" else host, port))
            self._thread.join(1)
        self.sock.close()
