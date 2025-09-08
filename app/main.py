
import json as _json
from app.routes import webhook_v3
from app.services.restaurant_manager import get_restaurant_manager
from fastapi import FastAPI, Request, HTTPException
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pathlib import Path
from typing import Dict, Any
import os
from datetime import datetime
from dotenv import load_dotenv
from app.utils.parse_menu import transform_menu

# Load environment variables
load_dotenv()

# Check required environment variables
required_vars = [
    "WHATSAPP_ACCESS_TOKEN",
    "WHATSAPP_VERIFY_TOKEN",
    "GROQ_API_KEY",
    "ENVIRONMENT"
]

missing_vars = [var for var in required_vars if not os.getenv(var)]
if missing_vars:
    print(
        f"ERROR: Missing required environment variables: {', '.join(missing_vars)}")
    print("Application will continue, but functionality may be limited.")

# Disable redirects for trailing slashes
app = FastAPI(title="WhatsApp OrderBot - Multi-Restaurant Platform",
              redirect_slashes=False)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Restrict in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(webhook_v3.router)
print("🚀 Using Webhook V3 with Multi-Restaurant support")

# Add middleware to log ALL requests


@app.middleware("http")
async def log_requests(request: Request, call_next):
    import time
    start_time = time.time()

    # Log the incoming request
    # print(f"🌐 REQUEST: {request.method} {request.url}")
    # print(f"🌐 Headers: {dict(request.headers)}")

    response = await call_next(request)

    process_time = time.time() - start_time
    # print(f"🌐 RESPONSE: {response.status_code} in {process_time:.2f}s")

    return response


# app.include_router(orders.router)  # Commented out - orders endpoint not needed


@app.get("/webhook")
async def verify_webhook_root(request: Request):
    """Root level webhook verification"""
    from app.routes.webhook_v3 import verify_webhook
    return await verify_webhook(request)


@app.post("/webhook")
async def handle_webhook_root(request: Request):
    """Root level webhook handler"""
    from app.routes.webhook_v3 import handle_webhook
    return await handle_webhook(request)


@app.post("/new-msg")
async def handle_new_msg_from_frame_tool(request: Request):
    """Handle new message from Frame Debug Tool"""
    ENVIRONMENT = os.getenv("ENVIRONMENT")
    if ENVIRONMENT != "dev": return JSONResponse(content={"msg": "No cuentas con los permisos necesarios para realizar la operación.", "data": None}, status_code=401)

    from app.routes.webhook_v3 import process_incoming_message
    body = await request.json()

    text_msg = await process_incoming_message(body, body.get("to", ""), True)
    return {
        "data": {
            "msg": {
                "text": text_msg,
                "inception": "ai"
            },
        },
        "msg": "",
        "logs": []
    }


class UpdateMenuRequest(BaseModel):
    key: str | None = None
    menu_text: str
    restaurant_id: str | None = None


@app.post("/menu/update")
async def update_menu(request: Request, body: UpdateMenuRequest):
    """Update a restaurant's menu in-memory for active WhatsApp sessions.
    Accepts a JSON string of the full menu and replaces the current stored menu.
    """

    # Identify target restaurant by restaurant_id
    rm = get_restaurant_manager()
    if not body.restaurant_id:
        return JSONResponse(content={"msg": "restaurant_id is required", "data": None}, status_code=400)

    restaurant = rm.get_restaurant_by_id(body.restaurant_id)
    if not restaurant:
        return JSONResponse(content={"msg": "Restaurant not found", "data": None}, status_code=404)

    # Parse menu_text as JSON
    try:
        new_menu = _json.loads(body.menu_text)
        if not isinstance(new_menu, dict):
            raise ValueError("menu_text must be a JSON object")
    except Exception as e:
        return JSONResponse(content={"msg": f"Invalid menu_text: {e}", "data": None}, status_code=400)

    # Update in-memory menu
    restaurant["menu_data"] = new_menu

    # Basic stats
    categories = new_menu.get("categories", []) if isinstance(new_menu, dict) else []
    items_count = 0
    try:
        items_count = sum(len(c.get("items", [])) for c in categories if isinstance(c, dict))
    except Exception:
        items_count = 0

    return {
        "msg": "OK",
        "data": {
            "restaurant_id": restaurant.get("id"),
            "restaurant_name": restaurant.get("name"),
            "items_count": items_count,
            "timestamp": datetime.now().isoformat(),
        },
    }

class MenuUpdate(BaseModel):
    menu_data: Dict[str, Any]

@app.post("/menu/todo_empanadas/update")
async def parse_and_update_todo_empanadas_menu(menu_update: MenuUpdate):
    """
    Webhook endpoint to receive new menu data for Todo Empanadas, parse it, and update the menu JSON file.
    """
    try:
        source_data = {"menu_data": menu_update.menu_data}

        # Transform the menu data using the logic from parse_menu.py
        transformed_data = transform_menu(source_data)

        # Save the transformed data to todo_empanadas_menu.json
        menu_file_path = Path("config/todo_empanadas_menu.json")
        with open(menu_file_path, 'w', encoding='utf-8') as f:
            _json.dump(transformed_data, f, indent=2, ensure_ascii=False)

        print(f"[INFO] Todo Empanadas menu updated and parsed successfully via webhook.")
        
        # Also update the in-memory menu for the restaurant manager
        rm = get_restaurant_manager()
        restaurant = rm.get_restaurant_by_id("todo_empanadas")
        if restaurant:
            restaurant["menu_data"] = transformed_data
            print(f"[INFO] In-memory menu for Todo Empanadas updated.")

        return {
            "status": "success",
            "message": "Todo Empanadas menu updated, parsed and saved successfully",
            "restaurant_name": transformed_data.get("restaurant_name"),
        }
        
    except Exception as e:
        print(f"Error updating menu via webhook: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to update menu: {str(e)}"
        )

@app.get("/menu/todo_empanadas")
async def get_todo_empanadas_menu():
    """Get the current Todo Empanadas menu data."""
    try:
        menu_file_path = Path("config/todo_empanadas_menu.json")
        with open(menu_file_path, 'r', encoding='utf-8') as f:
            menu_data = _json.load(f)
        return menu_data
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Todo Empanadas menu data not found.")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to read menu data: {str(e)}")


@app.get("/")
async def root():
    """Root endpoint showing system status"""
    from app.services.restaurant_manager import get_restaurant_manager
    rm = get_restaurant_manager()
    restaurant_names = rm.get_restaurant_names()

    return {
        "message": "Multi-Restaurant WhatsApp OrderBot API",
        "status": "online",
        "version": "v3.0.0 | Multi-Restaurant Platform",
        "restaurants": restaurant_names,
        "webhook_version": "v3",
        "features": [
            "Multi-restaurant support",
            "Dynamic instruction building",
            "Voice agent patterns",
            "Restaurant-specific POS integration",
            "Session persistence",
            "Conversation history tracking"
        ]
    }


@app.get("/health")
async def health_check():
    """Health check endpoint for deployment monitoring"""
    from app.services.restaurant_manager import get_restaurant_manager

    try:
        rm = get_restaurant_manager()
        restaurant_stats = rm.get_restaurant_stats()

        return {
            "status": "healthy",
            "service": "Multi-Restaurant WhatsApp OrderBot",
            "architecture": "Voice-Agent-Adapted",
            "webhook_version": "v3",
            "total_restaurants": restaurant_stats["total_restaurants"],
            "configured_restaurants": list(restaurant_stats["restaurants"].keys()),
            "timestamp": datetime.now().isoformat()
        }
    except Exception as e:
        return {
            "status": "unhealthy",
            "error": str(e),
            "timestamp": datetime.now().isoformat()
        }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8080, reload=True)
