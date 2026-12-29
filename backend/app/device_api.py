"""LAN access and device stats routes.

Kept separate from the core API module so network exposure and host sensor
helpers have one clear home.
"""
from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from . import hoststats, network
from .config import DEFAULT_PORT
from .deps import AuthContext, get_state, require_api_auth, require_mutation_auth
from .state import LanAccessRequest

router = APIRouter()


def _lan_access_payload(state: Any, request: Request) -> dict[str, Any]:
    addresses = network.local_addresses(force=True)
    port = request.url.port or DEFAULT_PORT
    urls = [f"http://{item['ip']}:{port}" for item in addresses]
    return {
        "enabled": bool(state.lan_access_enabled),
        "local_client": network.is_loopback_client(
            request.client.host if request.client else ""
        ),
        "port": port,
        "hostname": network.machine_hostname(),
        "addresses": addresses,
        "urls": urls,
        "gateway_urls": [f"{url}/v1" for url in urls],
        "auto_disable_note": "LAN access turns off when the service restarts.",
        "generated_at": time.time(),
    }


@router.get("/api/network/access")
def network_access(
    request: Request,
    state: Any = Depends(get_state),
    _: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    return _lan_access_payload(state, request)


@router.post("/api/network/lan-access")
def network_lan_access(
    payload: LanAccessRequest,
    request: Request,
    state: Any = Depends(get_state),
    _: AuthContext = Depends(require_mutation_auth),
) -> dict[str, Any]:
    client_host = request.client.host if request.client else ""
    if not network.is_loopback_client(client_host):
        raise HTTPException(
            status_code=403,
            detail="Change LAN access on the computer that runs TokenRouter Command Center.",
        )
    state.lan_access_enabled = bool(payload.enabled)
    return _lan_access_payload(state, request)


@router.get("/api/host/stats")
def host_stats(
    _: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    return hoststats.collect_host_stats()
