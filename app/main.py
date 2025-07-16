from app.db import crud, models
from app.routes import webhook, orders, admin
from app.db.models import Base, engine, get_db
from fastapi import FastAPI, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
import os
import json
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Check required environment variables
required_vars = [
    "OPENAI_API_KEY",
    "WHATSAPP_PHONE_NUMBER_ID",
    "WHATSAPP_ACCESS_TOKEN",
    "WHATSAPP_VERIFY_TOKEN"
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
app = FastAPI(title="WhatsApp OrderBot - Rocket Pizza Co",
              redirect_slashes=False)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Restrict in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(webhook.router)
app.include_router(orders.router)
app.include_router(admin.router)

@app.get("/webhook")
async def verify_webhook_root(request: Request):
    """Root level webhook verification"""
    from app.routes.webhook import verify_webhook
    return await verify_webhook(request)


@app.post("/webhook")
async def handle_webhook_root(request: Request, db=Depends(get_db)):
    """Root level webhook handler"""
    from app.routes.webhook import handle_webhook
    return await handle_webhook(request, db)


@app.get("/")
async def root():
    return {
        "message": "Rocket Pizza Co WhatsApp API",
        "status": "online",
        "version": "v0.1.0 | Rocket Pizza Co",
        "changes": "new tools and agent structure",
    }


@app.get("/health")
async def health_check():
    """Health check endpoint for deployment monitoring"""
    return {
        "status": "healthy",
        "service": "WhatsApp OrderBot",
        "architecture": "VOICE-Adapted",
        "timestamp": json.dumps({"now": "ready"})
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8080, reload=True)
