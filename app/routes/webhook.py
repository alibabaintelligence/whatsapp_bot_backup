from fastapi import APIRouter, Depends, Request, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
import json
import os
import httpx
from typing import Optional

from app.db import crud, models
from app.db.models import get_db
from app.services.nlu_processor import WhatsAppNLUProcessor

# Changed from /webhook to "" so both /webhook and /webhook/ work
router = APIRouter(prefix="/webhook", tags=["webhook"])

# WhatsApp configuration
WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN")
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID")
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "your_verify_token")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")

# Initialize WhatsApp NLU Processor (VAPI-style)
firebase_config = None
if os.getenv("GOOGLE_APPLICATION_CREDENTIALS"):
    try:
        firebase_creds = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        if firebase_creds:
            # Check if it's a file path or JSON content
            if firebase_creds.startswith('{') and firebase_creds.endswith('}'):
                # It's JSON content (from Fly.io secret)
                firebase_config = json.loads(firebase_creds)
                print(f"🔥 Firebase config loaded from JSON content")
            elif os.path.exists(firebase_creds):
                # It's a file path
                firebase_config = firebase_creds
                print(f"🔥 Firebase config found at path: {firebase_creds}")
            else:
                print("⚠️ Firebase config invalid format")
        else:
            print("⚠️ Firebase config environment variable empty")
    except Exception as e:
        print(f"⚠️ Error reading Firebase config: {e}")

whatsapp_processor = WhatsAppNLUProcessor(
    groq_api_key=GROQ_API_KEY or "",
    firebase_config=firebase_config
)

async def send_whatsapp_message(phone_number: str, message: str):
    """Enviar mensaje por WhatsApp Business API"""
    url = f"https://graph.facebook.com/v18.0/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    
    payload = {
        "messaging_product": "whatsapp",
        "to": phone_number,
        "type": "text",
        "text": {"body": message}
    }
    
    headers = {
        "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}",
        "Content-Type": "application/json"
    }
    
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(url, json=payload, headers=headers)
            
            if response.status_code == 200:
                print(f"✅ Mensaje enviado a {phone_number}: {message[:50]}...")
                return response.json()
            else:
                print(f"❌ Error enviando mensaje: {response.status_code} - {response.text}")
                return None
                
    except Exception as e:
        print(f"❌ Exception enviando mensaje: {e}")
        return None

@router.get("/")
async def verify_webhook(request: Request):
    """Verificación de webhook de WhatsApp"""
    mode = request.query_params.get("hub.mode")
    token = request.query_params.get("hub.verify_token")
    challenge = request.query_params.get("hub.challenge")
    
    if mode == "subscribe" and token == WHATSAPP_VERIFY_TOKEN:
        print("✅ Webhook verified successfully")
        if challenge:
            return int(challenge)
        return "WEBHOOK_VERIFIED"
    else:
        print("❌ Webhook verification failed")
        raise HTTPException(status_code=403, detail="Verification failed")

@router.post("/")
async def handle_webhook(request: Request, db: Session = Depends(get_db)):
    """Manejar mensajes entrantes de WhatsApp con processor VAPI"""
    try:
        body = await request.json()
        print(f"📱 Webhook received: {json.dumps(body, indent=2)}")
        
        # Verificar que es un mensaje de WhatsApp Business
        if body.get("object") != "whatsapp_business_account":
            return JSONResponse({"status": "ignored"})
        
        # Procesar cada entrada
        for entry in body.get("entry", []):
            for change in entry.get("changes", []):
                if change.get("field") == "messages":
                    value = change.get("value", {})
                    
                    # Procesar mensajes entrantes
                    messages = value.get("messages", [])
                    for message in messages:
                        await process_incoming_message(message, value, db)
                    
                    # Procesar estados de mensajes (entregado, leído, etc.)
                    statuses = value.get("statuses", [])
                    for status in statuses:
                        await process_message_status(status)
        
        return JSONResponse({"status": "success"})
        
    except Exception as e:
        print(f"❌ Error in webhook handler: {e}")
        return JSONResponse({"status": "error", "message": str(e)})

async def process_incoming_message(message: dict, value: dict, db: Session):
    """Procesar mensaje entrante individual"""
    try:
        message_type = message.get("type")
        phone_number = message.get("from")
        message_id = message.get("id")
        timestamp = message.get("timestamp")
        
        if not phone_number:
            print("❌ No phone number in message")
            return
        
        # Enviar recibo de lectura + indicador de "escribiendo" (Blue tick + typing)
        try:
            from app.services.whatsapp import mark_read_and_typing
            mark_read_and_typing(WHATSAPP_PHONE_NUMBER_ID, message_id)
        except Exception as e:
            print(f"⚠️ No se pudo marcar como leído/typing: {e}")

        # Solo procesar mensajes de texto por ahora
        if message_type != "text":
            print(f"📱 Mensaje tipo '{message_type}' ignorado de {phone_number}")
            
            # Respuesta para tipos no soportados
            unsupported_response = "Hola! 😊 Por ahora solo puedo procesar mensajes de texto. ¿Podrías escribir tu pedido?"
            await send_whatsapp_message(phone_number, unsupported_response)
            return
        
        # Extraer texto del mensaje
        text_content = message.get("text", {})
        message_body = text_content.get("body", "").strip()
        
        if not message_body:
            print(f"📱 Mensaje vacío ignorado de {phone_number}")
            return
        
        print(f"📱 Procesando mensaje de {phone_number}: '{message_body}'")
        
        # Get or create user in database for tracking
        user = crud.get_or_create_user(db, phone_number)
        
        # Procesar con VAPI-style processor
        bot_response = await whatsapp_processor.process_whatsapp_message(
            phone_number=phone_number,
            message_text=message_body
        )
        
        # Enviar respuesta
        if bot_response:
            await send_whatsapp_message(phone_number, bot_response)
            print(f"🤖 Respuesta enviada a {phone_number}: '{bot_response[:50]}...'")
        else:
            # Fallback si el processor falla
            fallback_response = "Disculpa, tengo problemas técnicos. ¿Podrías intentar de nuevo en un momento? 🤖"
            await send_whatsapp_message(phone_number, fallback_response)
            print(f"⚠️ Enviada respuesta fallback a {phone_number}")
        
    except Exception as e:
        print(f"❌ Error procesando mensaje: {e}")
        
        # Respuesta de error para el usuario
        error_response = "Disculpa, ocurrió un error procesando tu mensaje. ¿Podrías intentar de nuevo? 😅"
        try:
            if phone_number:
                await send_whatsapp_message(phone_number, error_response)
        except:
            pass

async def process_message_status(status: dict):
    """Procesar estados de mensajes (entregado, leído, etc.)"""
    status_type = status.get("status")
    recipient_id = status.get("recipient_id")
    message_id = status.get("id")
    timestamp = status.get("timestamp")
    
    # Solo log para debugging, no necesitamos responder a estados
    print(f"📊 Estado de mensaje {message_id}: {status_type} para {recipient_id}")

# Endpoint adicional para métricas
@router.get("/metrics")
async def get_whatsapp_metrics():
    """Obtener métricas del WhatsApp bot"""
    try:
        metrics = whatsapp_processor.get_metrics()
        return {
            "status": "active",
            "whatsapp_metrics": metrics,
            "active_conversations": len(whatsapp_processor.active_conversations),
            "system_health": {
                "avg_response_time": f"{metrics['avg_response_time']:.2f}s",
                "success_rate": f"{metrics['success_rate']:.1f}%",
                "total_conversations": metrics["total_conversations"],
                "successful_orders": metrics["successful_orders"]
            }
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}

# Endpoint para limpiar conversaciones viejas manualmente
@router.post("/cleanup")
async def cleanup_conversations():
    """Limpiar conversaciones inactivas"""
    try:
        before_count = len(whatsapp_processor.active_conversations)
        whatsapp_processor.cleanup_old_conversations(max_age_hours=2)
        after_count = len(whatsapp_processor.active_conversations)
        cleaned = before_count - after_count
        
        return {
            "status": "success",
            "conversations_cleaned": cleaned,
            "remaining_conversations": after_count
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}

# Firebase connection test endpoint
@router.get("/firebase-test")
async def test_firebase_connection():
    """Test Firebase/Firestore connection"""
    try:
        if not whatsapp_processor.db:
            return {
                "status": "error", 
                "message": "Firebase not initialized",
                "firestore_connected": False
            }
        
        # Try a simple Firestore operation
        test_collection = whatsapp_processor.db.collection("_connection_test")
        test_doc = test_collection.document("test")
        
        # Write a test document
        test_data = {
            "test": True,
            "timestamp": "2024-01-01T00:00:00Z",
            "source": "whatsapp_bot_connection_test"
        }
        test_doc.set(test_data)
        
        # Read it back
        doc = test_doc.get()
        if doc.exists:
            # Clean up test document
            test_doc.delete()
            
            return {
                "status": "success",
                "message": "Firestore connection working",
                "firestore_connected": True,
                "test_write_read": "success"
            }
        else:
            return {
                "status": "error",
                "message": "Test document not found after write",
                "firestore_connected": False
            }
            
    except Exception as e:
        return {
            "status": "error",
            "message": f"Firebase connection test failed: {str(e)}",
            "firestore_connected": False
        } 