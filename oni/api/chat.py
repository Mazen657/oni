import json
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    conversation_id: Optional[str] = None
    sensitive: bool = False


def build_chat_router(orchestrator, client) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    @router.post("/agent/chat", dependencies=client)
    def chat(b: ChatIn):
        return orchestrator.chat(b.message, b.conversation_id, b.sensitive)

    @router.post("/agent/chat/stream", dependencies=client)
    def chat_stream(b: ChatIn):
        def events():
            try:
                for ev in orchestrator.chat_stream(b.message, b.conversation_id, b.sensitive):
                    yield "data: " + json.dumps(ev, default=str) + "\n\n"
            except Exception as e:
                yield "data: " + json.dumps({"type": "error", "message": str(e)}) + "\n\n"
        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    return router
