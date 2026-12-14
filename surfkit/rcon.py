"""Source RCON client. Every request gets its own id, because srcds sends stray
packets after long replies and they would otherwise be attributed to the next command."""
import socket
import struct


class RconError(Exception):
    pass


class Rcon:
    AUTH, AUTH_REPLY, EXEC, REPLY = 3, 2, 2, 0

    def __init__(self, host, port, password, timeout=6):
        self._id = 10
        try:
            self.sock = socket.create_connection((host, port), timeout)
            self.sock.settimeout(timeout)
            self._send(1, self.AUTH, password)
            while True:
                rid, kind, _ = self._recv()
                if kind == self.AUTH_REPLY:
                    break
        except OSError as e:
            raise RconError(f"server not answering: {e}") from e
        if rid == -1:
            self.close()
            raise RconError("RCON password rejected")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def _send(self, rid, kind, body):
        data = struct.pack("<ii", rid, kind) + body.encode("utf-8") + b"\0\0"
        self.sock.sendall(struct.pack("<i", len(data)) + data)

    def _exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise RconError("connection closed by server")
            buf += chunk
        return buf

    def _recv(self):
        size = struct.unpack("<i", self._exact(4))[0]
        if not 10 <= size <= 1 << 20:
            raise RconError("malformed RCON packet")
        data = self._exact(size)
        rid, kind = struct.unpack("<ii", data[:8])
        return rid, kind, data[8:-2]

    def run(self, command):
        """Run one console command and return its full output."""
        if any(c in command for c in "\r\n\0"):
            raise RconError("command must be a single line")
        rid, self._id = self._id, self._id + 2
        out = b""
        try:
            self._send(rid, self.EXEC, command)
            self._send(rid + 1, self.REPLY, "")
            while True:
                got, _, body = self._recv()
                if got == rid + 1:
                    return out.decode("utf-8", "replace")
                if got == rid:
                    out += body
        except OSError as e:
            raise RconError(f"lost connection: {e}") from e
