"""How an app window answers a request to use its controls (mcp/ui_bridge)."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter
from pydantic import BaseModel

from ..mcp import ui_bridge

router = APIRouter()


class UiReply(BaseModel):
    result: Any = None
    error: Optional[str] = None


@router.post("/api/ui/claim/{request_id}")
def ui_claim(request_id: str):
    return {"yours": ui_bridge.claim(request_id)}


@router.post("/api/ui/reply/{request_id}")
def ui_reply(request_id: str, reply: UiReply):
    return {"ok": ui_bridge.answer(request_id, reply.model_dump())}
