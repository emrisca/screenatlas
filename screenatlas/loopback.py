"""Shared helpers for ScreenAtlas's loopback HTTP servers.

Local servers bind to 127.0.0.1, but a remote page can still reach them through
DNS rebinding. Requiring a loopback ``Host`` header for the exact bound port
rejects those requests.
"""
import socketserver
from http.server import ThreadingHTTPServer


class LoopbackHTTPServer(ThreadingHTTPServer):
    """A loopback-only server that never resolves its own name.

    ``HTTPServer.server_bind`` fills ``server_name`` from ``socket.getfqdn``,
    which can stall for seconds or minutes when reverse DNS is unavailable.
    The name is cosmetic for these servers, so the bound address is used.
    """

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port


LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def host_allowed(header, server_port):
    """Return True only for a loopback host header naming this server's port."""
    header = (header or "").strip().lower()
    if header.startswith("["):
        hostname, separator, rest = header[1:].partition("]")
        if separator and rest and not rest.startswith(":"):
            return False
        port = rest[1:] if rest else ""
    else:
        hostname, _, port = header.partition(":")
    if hostname not in LOOPBACK_HOSTS:
        return False
    if port and not port.isdigit():
        return False
    return int(port or 80) == server_port
