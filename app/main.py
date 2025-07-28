from app.db import crud, models
from app.routes import orders
from app.db.models import Base, engine, get_db
from fastapi import FastAPI, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
import os
import json
from datetime import datetime
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Check required environment variables
required_vars = [
    "WHATSAPP_ACCESS_TOKEN",
    "WHATSAPP_VERIFY_TOKEN",
    "GROQ_API_KEY"
]

missing_vars = [var for var in required_vars if not os.getenv(var)]
if missing_vars:
    print(
        f"ERROR: Missing required environment variables: {', '.join(missing_vars)}")
    print("Application will continue, but functionality may be limited.")

# Import after env vars check to avoid immediate crashes

# Create database tables
try:
    Base.metadata.create_all(bind=engine)
except Exception as e:
    print(f"WARNING: Could not create database tables: {e}")
    print("Application will continue, but database functionality may be limited.")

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

from app.routes import webhook_v3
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


app.include_router(orders.router)

@app.get("/webhook")
async def verify_webhook_root(request: Request):
    """Root level webhook verification"""
    from app.routes.webhook_v3 import verify_webhook
    return await verify_webhook(request)


@app.post("/webhook")
async def handle_webhook_root(request: Request, db=Depends(get_db)):
    """Root level webhook handler"""
    from app.routes.webhook_v3 import handle_webhook
    return await handle_webhook(request, db)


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
