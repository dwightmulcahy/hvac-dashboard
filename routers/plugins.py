"""Kiosk info-screen plugins: list, data, settings."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import plugin_host

router = APIRouter(prefix="/plugins", tags=["plugins"])


class FooterIcons(BaseModel):
    ids: list[str]


class PluginUpdate(BaseModel):
    enabled: bool | None = None
    config: dict = {}


def _get(plugin_id: str) -> plugin_host.Plugin:
    p = plugin_host.PLUGINS.get(plugin_id)
    if p is None:
        raise HTTPException(status_code=404, detail="No such plugin")
    return p


@router.get("")
async def list_plugins():
    return {"plugins": [plugin_host.describe(p) for p in plugin_host.PLUGINS.values()],
            "footer": plugin_host.footer_icons()}


@router.post("/footer-icons")
async def set_footer_icons(body: FooterIcons):
    """Set from the kiosk itself, so operators may (auth_middleware)."""
    try:
        plugin_host.set_footer_icons(body.ids)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return {"footer": plugin_host.footer_icons()}


@router.get("/{plugin_id}/data")
async def plugin_data(plugin_id: str):
    """Last good data, kept through failed fetches (see `error` and `stale`)."""
    p = _get(plugin_id)
    return {"data": p.data, **plugin_host.status(p)}


@router.put("/{plugin_id}")
async def update_plugin(plugin_id: str, body: PluginUpdate):
    """Admin only (auth_middleware). Returns at once; the fetch runs in the background."""
    p = _get(plugin_id)
    try:
        plugin_host.update(p, body.enabled, body.config)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return plugin_host.describe(p)
