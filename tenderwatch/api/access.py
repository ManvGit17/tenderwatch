"""Access rule shared by the internal routes (`/live/*`, `/metrics`): local callers only."""

from __future__ import annotations

import ipaddress

from fastapi import HTTPException, Request, status


def local_only(request: Request) -> None:
    """Allow loopback and private-network callers (the host, the compose network); refuse others.

    These routes have no other authentication: ADR 0012 and 0013 record that a public
    deployment needs real authentication in front of them.
    """
    host = request.client.host if request.client else ""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if host != "testclient" and (ip is None or not (ip.is_loopback or ip.is_private)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "local callers only")
