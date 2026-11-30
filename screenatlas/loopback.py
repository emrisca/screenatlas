"""Host-header validation shared by ScreenAtlas's loopback HTTP servers.

Local servers bind to 127.0.0.1, but a remote page can still reach them through
DNS rebinding. Requiring a loopback ``Host`` header for the exact bound port
rejects those requests.
"""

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
