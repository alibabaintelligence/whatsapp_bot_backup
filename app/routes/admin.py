from fastapi import APIRouter, Depends, HTTPException, Request
import os, json
from app.routes.webhook import whatsapp_processor   # instance created in webhook.py

router = APIRouter(prefix="/admin", tags=["admin"])

def check_token(request: Request):
    token = request.headers.get("X-Admin-Token") or request.query_params.get("token")
    if token != os.getenv("ADMIN_TOKEN"):
        raise HTTPException(status_code=401, detail="Unauthorized")

@router.get("/conversations", dependencies=[Depends(check_token)])
async def list_conversations():
    """
    Returns all active conversations plus the raw file on disk (if any)
    """
    in_memory = whatsapp_processor.active_conversations
    on_disk = None
    try:
        with open("/data/whatsapp_conversations.json", encoding="utf-8") as f:
            on_disk = json.load(f)
    except FileNotFoundError:
        pass
    return {
        "active_count": len(in_memory),
        "active_conversations": in_memory,
        "saved_file_exists": on_disk is not None,
        "saved_conversations": on_disk
    }
