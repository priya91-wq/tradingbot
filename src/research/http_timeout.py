"""
http_timeout.py -- make sure Alpaca market-data requests can never wait forever.

Why this exists
    alpaca-py sends its HTTP requests through a `requests.Session` and does not set a
    timeout. The `requests` library's own default is "no timeout", so a connection that
    goes silent (Wi-Fi drops, a server accepts the connection and never answers) could
    freeze a multi-hour experiment on a single line of code.

What it does
    It mounts a small adapter on the client's session. Any request that does not already
    carry its own timeout gets one:
        connect timeout  how long to wait for the connection to open
        read timeout     how long to wait for data once connected (per read, not for the
                         whole download; a server that dribbles bytes can still take longer)
    When a timeout fires, `requests` raises ConnectTimeout / ReadTimeout. The collector
    already catches errors, so the poll is recorded as an error row and the run continues.

Limits
    * Not covered: a hang inside the operating system's DNS lookup, before any connection.
    * It relies on alpaca-py keeping its session in the attribute `_session`. If a future
      version changes that, install_request_timeout() raises RuntimeError instead of
      silently running with no timeout.

Compatible with Python 3.9+. Read-only: contains nothing about orders.
"""

from typing import Tuple

import requests
from requests.adapters import HTTPAdapter

DEFAULT_CONNECT_SECONDS = 5.0
DEFAULT_READ_SECONDS = 15.0


class TimeoutHTTPAdapter(HTTPAdapter):
    """An HTTPAdapter that applies a default (connect, read) timeout to every request."""

    def __init__(self, *args, timeout: Tuple[float, float] = (DEFAULT_CONNECT_SECONDS, DEFAULT_READ_SECONDS),
                 **kwargs):
        self.timeout = timeout
        super().__init__(*args, **kwargs)

    def send(self, request, **kwargs):
        if kwargs.get("timeout") is None:       # keep a timeout the caller chose explicitly
            kwargs["timeout"] = self.timeout
        return super().send(request, **kwargs)


def install_request_timeout(client, connect_seconds: float = DEFAULT_CONNECT_SECONDS,
                            read_seconds: float = DEFAULT_READ_SECONDS) -> Tuple[float, float]:
    """Install the timeout on an alpaca-py data client. Returns the (connect, read) pair applied.

    Raises RuntimeError if the client has no requests.Session to protect: failing loudly is
    safer than running a long experiment with no timeout.
    """
    if connect_seconds <= 0 or read_seconds <= 0:
        raise ValueError("timeouts must be positive")
    session = getattr(client, "_session", None)
    if not isinstance(session, requests.Session):
        raise RuntimeError("Could not find the HTTP session inside the Alpaca client, so a request "
                           "timeout cannot be enforced. Stopping rather than running without one.")
    adapter = TimeoutHTTPAdapter(timeout=(connect_seconds, read_seconds))
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return (connect_seconds, read_seconds)
