"""
Webhook V3 - Multi-Restaurant Support with Phone Number ID Routing
"""
from fastapi import APIRouter, Request, HTTPException
import asyncio
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
import json
import os
import httpx
from typing import Optional
import time
import hashlib
import re
from datetime import datetime

from app.services.restaurant_manager import get_restaurant_manager
from app.services.whatsapp_agent_v3 import MultiRestaurantConversationManager, is_restaurant_open
from app.services.admin_portal import send_msg_to_admin_portal
from app.utils.phone_utils import normalize_phone_number

# Router configuration
router = APIRouter(prefix="/webhook", tags=["webhook"])

# WhatsApp configuration
WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN")
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "your_verify_token")
# GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

# Initialize restaurant manager
restaurant_manager = get_restaurant_manager()

# Initialize multi-restaurant conversation manager
conversation_manager = MultiRestaurantConversationManager(
    google_api_key=GEMINI_API_KEY or "",
    persistence_path="/data/whatsapp_multi_sessions.json"
)

# Message deduplication cache - prevents processing same message multiple times
# Format: {message_id: timestamp}
processed_messages = {}
DEDUPLICATION_WINDOW = 300  # 5 minutes in seconds

def cleanup_old_processed_messages():
    """Remove old entries from processed messages cache"""
    current_time = time.time()
    expired_ids = [msg_id for msg_id, timestamp in processed_messages.items() 
                   if current_time - timestamp > DEDUPLICATION_WINDOW]
    for msg_id in expired_ids:
        del processed_messages[msg_id]

def has_processed_message(message_id: str) -> bool:
    """Check if we've already processed this message"""
    cleanup_old_processed_messages()
    return message_id in processed_messages

def mark_message_processed(message_id: str):
    """Mark message as processed"""
    processed_messages[message_id] = time.time()

print(f"🚀 Multi-Restaurant Webhook V3 initialized")
print(f"📱 Configured restaurants: {', '.join(restaurant_manager.get_restaurant_names())}")


def normalize_phone_for_session_key(phone: str) -> str:
    """
    Normalize phone number to consistent E.164 format for session keys.
    This ensures all phone numbers (with or without +, with or without spaces, 
    with or without the mobile prefix '1' in Mexican numbers) are standardized.
    
    Args:
        phone: Phone number in any format (e.g., "+52 1 834 287 0544", "528342870544")
    
    Returns:
        Normalized phone number in E.164 format (e.g., "+528342870544")
    """
    # Use the reliable phone utility
    normalized = normalize_phone_number(phone)
    if normalized:
        print(f"📱 Phone normalization: {phone} → {normalized}")
        return normalized
    else:
        print(f"⚠️ Phone normalization failed for {phone}, using original")
        return phone


def get_phone_number_id_from_webhook(webhook_data: dict) -> Optional[str]:
    """Extract phone number ID from webhook data"""
    try:
        for entry in webhook_data.get("entry", []):
            for change in entry.get("changes", []):
                if change.get("field") == "messages":
                    value = change.get("value", {})
                    # The phone number ID is in the value.metadata.phone_number_id
                    metadata = value.get("metadata", {})
                    phone_number_id = metadata.get("phone_number_id")
                    if phone_number_id:
                        return phone_number_id
    except Exception as e:
        print(f"❌ Error extracting phone number ID: {e}")
    return None


async def send_whatsapp_message(phone_number_id: str, recipient_phone: str, message: str):
    """Send WhatsApp message using specific phone number ID"""
    url = f"https://graph.facebook.com/v18.0/{phone_number_id}/messages"
    
    payload = {
        "messaging_product": "whatsapp",
        "to": recipient_phone,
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
                return response.json()
            else:
                print(f"❌ Send failed ({response.status_code}): {response.text}")
                return None
                
    except Exception as e:
        print(f"❌ Exception sending message: {e}")
        return None


@router.get("/")
async def verify_webhook(request: Request):
    """Webhook verification for WhatsApp"""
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
async def handle_webhook(request: Request):
    """Handle incoming WhatsApp messages with multi-restaurant routing"""
    try:
        body = await request.json()
        
        # Check if it's a WhatsApp Business message
        if body.get("object") != "whatsapp_business_account":
            print(f"⚠️ Non-WhatsApp object received: {body.get('object')}")
            return JSONResponse({"status": "ignored"})
        
        # Extract phone number ID to determine restaurant
        phone_number_id = get_phone_number_id_from_webhook(body)
        if not phone_number_id:
            print("❌ No phone number ID found in webhook")
            return JSONResponse({"status": "error", "message": "No phone number ID found"})
        
        # Verify restaurant configuration
        if not restaurant_manager.is_valid_phone_number_id(phone_number_id):
            print(f"❌ Unknown phone number ID: {phone_number_id}")
            return JSONResponse({"status": "error", "message": "Unknown restaurant phone number ID"})
        
        restaurant = restaurant_manager.get_restaurant_by_phone_id(phone_number_id)
        restaurant_name = restaurant['name'] if restaurant else 'Unknown'
        
        # print(f"📱 WEBHOOK → {restaurant_name} ({phone_number_id})")
        
        # Process each entry
        for entry in body.get("entry", []):
            for change in entry.get("changes", []):
                if change.get("field") == "messages":
                    value = change.get("value", {})
                    
                    # Process incoming messages
                    messages = value.get("messages", [])
                    for message in messages:
                        await process_incoming_message(message, phone_number_id)
                    
                    # # Process message statuses
                    # statuses = value.get("statuses", [])
                    # for status in statuses:
                    #     await process_message_status(status, phone_number_id)
        
        return JSONResponse({"status": "success"})
        
    except Exception as e:
        print(f"❌ Error in webhook handler: {e}")
        print(f"❌ Exception type: {type(e)}")
        import traceback
        print(f"❌ Full traceback: {traceback.format_exc()}")
        return JSONResponse({"status": "error", "message": str(e)})


async def process_incoming_message(message: dict, phone_number_id: str, just_return: bool = False):
    """Process individual incoming message for specific restaurant"""
    try:
        message_type = message.get("type")
        customer_phone = message.get("from")
        message_id = message.get("id")
        timestamp = message.get("timestamp")
        
        # Idempotency check - prevent duplicate processing
        if message_id and has_processed_message(message_id):
            print(f"🔄 Skipping duplicate message {message_id} from {customer_phone}")
            return
        elif not message_id:
            print(f"⚠️ Message from {customer_phone} has no ID - cannot deduplicate")
            # Create a fallback ID based on content and timestamp
            content_hash = hashlib.md5(f"{customer_phone}_{timestamp}_{message.get('text', {}).get('body', '')}".encode()).hexdigest()[:16]
            message_id = f"fallback_{content_hash}"
            if has_processed_message(message_id):
                print(f"🔄 Skipping duplicate message (fallback ID) from {customer_phone}")
                return
        
        if not customer_phone:
            print("❌ No customer phone number in message")
            return
        
        # Mark message as processed immediately to prevent race conditions
        if message_id:
            mark_message_processed(message_id)
        
        restaurant = restaurant_manager.get_restaurant_by_phone_id(phone_number_id)
        restaurant_name = restaurant['name'] if restaurant else 'Unknown'
        
        # Normalize phone number for consistent session management (do this early)
        normalized_phone = normalize_phone_for_session_key(customer_phone)
        
        # Send read receipt and typing indicator
        if not just_return:
            try:
                from app.services.whatsapp import mark_read_and_typing
                mark_read_and_typing(phone_number_id, message_id or "")
            except Exception as e:
                print(f"⚠️ Could not mark as read/typing: {e}")


        # Extract message text
        text_content = message.get("text", {})
        message_body = text_content.get("body", "").strip()

        asyncio.create_task(send_msg_to_admin_portal(
            phone_number_id=phone_number_id,
            customer_phone_number=normalized_phone,
            msg_inception="customer",
            msg_text=message_body
        ))

        # Process text and location messages
        if message_type == "text":            
            if not message_body:
                print(f"⚠️ {normalized_phone} → {restaurant_name}: empty message")
                return

        elif message_type == "location":
            # Extract location data
            location_data = message.get("location", {})
            latitude = location_data.get("latitude")
            longitude = location_data.get("longitude")
            address = location_data.get("address", "")
            name = location_data.get("name", "")
            
            if not latitude or not longitude:
                print(f"⚠️ {normalized_phone} → {restaurant_name}: location missing coordinates")
                error_response = "No pude obtener las coordenadas de tu ubicación. ¿Podrías enviarla de nuevo? 📍"

                log_body: str = f"""Failure: {normalized_phone} → {restaurant_name}: location missing coordinates\n\n{json.dumps(message)}"""

                asyncio.create_task(send_msg_to_admin_portal(
                    phone_number_id=phone_number_id,
                    customer_phone_number=normalized_phone,
                    msg_inception="ai",
                    msg_text=error_response,
                    logs=[
                        {
                            "type": "error",
                            "title": '[Error]: message_type == "location"',
                            "body": log_body
                        }
                    ]
                ))

                if not just_return:
                    await send_whatsapp_message(phone_number_id, normalized_phone, error_response)
                    return
                else:
                    return error_response
            
            # Format location as text for processing
            location_parts = []
            if name:
                location_parts.append(f"📍 {name}")
            if address:
                location_parts.append(f"🏠 {address}")
            location_parts.append(f"📐 {latitude}, {longitude}")
            
            message_body = f"[UBICACIÓN] {' | '.join(location_parts)}"
            print(f"📍 {normalized_phone} → {restaurant_name}: location shared - {latitude}, {longitude}")
            
        else:
            print(f"⚠️ {normalized_phone} → {restaurant_name}: unsupported type '{message_type}'")
            
            unsupported_response = f"Hola! 😊 Solo puedo procesar mensajes de texto y ubicaciones. ¿Podrías escribir tu pedido o enviar tu ubicación? 📍"

            log_body: str = f"""Failure: {normalized_phone} → {restaurant_name}: unsupported type '{message_type}'\n\n{json.dumps(message)}"""

            asyncio.create_task(send_msg_to_admin_portal(
                phone_number_id=phone_number_id,
                customer_phone_number=normalized_phone,
                msg_inception="ai",
                msg_text=unsupported_response,
                logs=[
                    {
                        "type": "error",
                        "title": '[Error]: message_type == "unsupported_response"',
                        "body": log_body
                    }
                ]
            ))

            if not just_return:
                await send_whatsapp_message(phone_number_id, normalized_phone, unsupported_response)
                return
            else:
                return unsupported_response

        # Get or create agent session for this customer and restaurant
        agent = await conversation_manager.get_or_create_session(
            normalized_phone, phone_number_id
        )

        agent.with_logs = True

        # Process message through restaurant-specific agent
        bot_response = await agent.process_message(message_body)

        # Save session state
        await conversation_manager.save_session(normalized_phone, phone_number_id, agent)

        # Send response
        if bot_response:
            asyncio.create_task(send_msg_to_admin_portal(
                phone_number_id=phone_number_id,
                customer_phone_number=normalized_phone,
                msg_inception="ai",
                msg_text=bot_response,
                logs=agent.admin_portal_logs
            ))

            if not just_return:
                await send_whatsapp_message(phone_number_id, normalized_phone, bot_response)
            else:
                return bot_response
        else:
            # Fallback if processor fails
            fallback_response = f"Disculpa, tengo problemas técnicos en {restaurant_name}. ¿Podrías intentar de nuevo? 🤖"
            log_body: str = f"""Failure: {restaurant_name} → {normalized_phone}"""

            asyncio.create_task(send_msg_to_admin_portal(
                phone_number_id=phone_number_id,
                customer_phone_number=normalized_phone,
                msg_inception="ai",
                msg_text=fallback_response,
                logs=[
                    {
                        "type": "error",
                        "title": '[Error]: NULL bot_response',
                        "body": log_body
                    }
                ]
            ))

            if not just_return:
                await send_whatsapp_message(phone_number_id, normalized_phone, fallback_response)
                print(f"⚠️ {restaurant_name} → {normalized_phone}: [FALLBACK]")
            else:
                return fallback_response
        
    except Exception as e:
        print(f"❌ Error processing message: {e}")
        
        # Send error response to customer
        error_response = "Disculpa, ocurrió un error procesando tu mensaje. Se reportó el error al equipo de soporte. 😅"
        try:
            if normalized_phone and phone_number_id:

                log_body: str = f"""Failure: {e}"""

                asyncio.create_task(send_msg_to_admin_portal(
                    phone_number_id=phone_number_id,
                    customer_phone_number=normalized_phone,
                    msg_inception="ai",
                    msg_text=error_response,
                    logs=[
                        {
                            "type": "error",
                            "title": '[Error]: System level error',
                            "body": log_body
                        }
                    ]
                ))

                if not just_return:
                    await send_whatsapp_message(phone_number_id, normalized_phone, error_response)
                else:
                    return error_response
        except:
            pass


@router.post("/orders/status")
async def post_order_status(request: Request):
    """Record an order status update for a given phone number/restaurant session.

    Expected JSON body:
    {
      "phone_number_id": "<whatsapp business phone id>",
      "phone_number": "<customer phone>",
      "order_id": "<external order id>",
      "new_status": "accept|deny|ready|sent|delivered|cancelled",
      "meta": { ... } // optional
    }
    """
    try:
        payload = await request.json()
        phone_number_id: Optional[str] = payload.get("phone_number_id")
        phone_number: Optional[str] = payload.get("phone_number")
        order_id: Optional[str] = payload.get("order_id")
        new_status: Optional[str] = payload.get("new_status")
        meta = payload.get("meta", {})

        if not phone_number_id or not phone_number or not order_id or not new_status:
            raise HTTPException(status_code=400, detail="Missing required fields")

        if not restaurant_manager.is_valid_phone_number_id(phone_number_id):
            raise HTTPException(status_code=404, detail="Unknown restaurant phone_number_id")

        # Normalize phone number for consistent session management
        normalized_phone = normalize_phone_for_session_key(phone_number)
        
        # Log what we're processing
        print(f"📊 ORDER STATUS UPDATE: {phone_number_id} → {normalized_phone}")
        print(f"   Order ID: {order_id}")
        print(f"   New Status: {new_status}")
        print(f"   Meta: {meta}")
        
        # Ensure session exists and load agent/call_state
        agent = await conversation_manager.get_or_create_session(normalized_phone, phone_number_id)
        cs = agent.call_state
        
        # Log current session state
        print(f"📋 SESSION STATE BEFORE UPDATE:")
        print(f"   last_order_id: {getattr(cs, 'last_order_id', 'None')}")
        print(f"   last_order_status: {getattr(cs, 'last_order_status', 'None')}")
        print(f"   conversation_log entries: {len(cs.conversation_log)}")

        # Update order status context on the session
        cs.last_order_id = order_id
        cs.last_order_status = new_status
        if new_status == 'accept':
            cs.last_order_confirmed_at = time.time()
            
        if not hasattr(cs, "order_status_history") or cs.order_status_history is None:
            cs.order_status_history = []
        cs.order_status_history.append({
            "order_id": order_id,
            "status": new_status,
            "meta": meta,
            "timestamp": time.time()
        })

        # Also log into conversation for context (system event)
        cs.conversation_log.append({
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
            "speaker": "system",
            "message": f"[Order Status] {order_id}: {new_status}",
        })

        await conversation_manager.save_session(normalized_phone, phone_number_id, agent)
        
        # Log what was saved
        print(f"✅ ORDER STATUS SAVED: {order_id} → {new_status} for {normalized_phone}")
        print(f"   Session updated with last_order_id: {cs.last_order_id}")
        print(f"   Session updated with last_order_status: {cs.last_order_status}")

        return {"status": "success", "recorded": True}
    except HTTPException:
        raise
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.post("/conversations/outbound")
async def post_outbound_message(request: Request):
    """Record a message that an external system already sent to the user.

    Expected JSON body:
    {
      "phone_number_id": "<whatsapp business phone id>",
      "phone_number": "<customer phone>",
      "message": "<text body>",
      "purpose": "confirmation_sent|order_status_sent|notification|...",
      "meta": { ... } // optional
    }
    """
    try:
        payload = await request.json()
        phone_number_id: Optional[str] = payload.get("phone_number_id")
        phone_number: Optional[str] = payload.get("phone_number")
        message_text: Optional[str] = payload.get("message")
        purpose: Optional[str] = payload.get("purpose")
        meta = payload.get("meta", {})

        if not phone_number_id or not phone_number or not message_text:
            raise HTTPException(status_code=400, detail="Missing required fields")

        if not restaurant_manager.is_valid_phone_number_id(phone_number_id):
            raise HTTPException(status_code=404, detail="Unknown restaurant phone_number_id")

        # Normalize phone number for consistent session management
        normalized_phone = normalize_phone_for_session_key(phone_number)
        
        # Log what we're processing
        print(f"📤 OUTBOUND MESSAGE LOG: {phone_number_id} → {normalized_phone}")
        print(f"   Purpose: {purpose}")
        print(f"   Message: {message_text[:100]}{'...' if len(message_text) > 100 else ''}")
        print(f"   Meta: {meta}")
        
        agent = await conversation_manager.get_or_create_session(normalized_phone, phone_number_id)
        cs = agent.call_state

        # Track in conversation context
        cs.conversation_log.append({
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
            "speaker": "external",
            "message": message_text,
            "purpose": purpose or "external_outbound"
        })
        if not hasattr(cs, "outbound_messages") or cs.outbound_messages is None:
            cs.outbound_messages = []
        cs.outbound_messages.append({
            "message": message_text,
            "purpose": purpose,
            "meta": meta,
            "timestamp": time.time()
        })

        await conversation_manager.save_session(normalized_phone, phone_number_id, agent)
        
        # Log what was saved
        print(f"✅ OUTBOUND MESSAGE SAVED: {purpose} for {normalized_phone}")
        print(f"   Message logged to conversation_log (length: {len(cs.conversation_log)})")
        print(f"   Outbound messages tracked (length: {len(cs.outbound_messages)})")

        return {"status": "success", "logged": True}
    except HTTPException:
        raise
    except Exception as e:
        return {"status": "error", "message": str(e)}

@router.get("/metrics")
async def get_webhook_metrics():
    """Get metrics for all restaurants"""
    try:
        # Get restaurant manager stats
        restaurant_stats = restaurant_manager.get_restaurant_stats()
        
        # Get conversation manager stats
        session_stats = conversation_manager.get_session_stats()
        
        return {
            "status": "active",
            "version": "webhook_v3_multi_restaurant",
            "restaurant_stats": restaurant_stats,
            "session_stats": session_stats,
            "active_conversations": session_stats["total_sessions"],
            "active_orders": session_stats["active_orders"]
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.get("/metrics/{restaurant_id}")
async def get_restaurant_metrics(restaurant_id: str):
    """Get metrics for a specific restaurant"""
    try:
        restaurant = restaurant_manager.get_restaurant_by_id(restaurant_id)
        if not restaurant:
            raise HTTPException(status_code=404, detail="Restaurant not found")
        
        phone_number_id = restaurant['phone_number_id']
        restaurant_sessions = conversation_manager.get_restaurant_sessions(phone_number_id)
        
        return {
            "status": "active",
            "restaurant": restaurant['name'],
            "restaurant_id": restaurant_id,
            "phone_number_id": phone_number_id,
            "active_sessions": len(restaurant_sessions),
            "sessions": restaurant_sessions
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.post("/cleanup")
async def cleanup_conversations():
    """Clean up old conversation sessions"""
    try:
        before_count = conversation_manager.get_session_stats()["total_sessions"]
        cleaned = conversation_manager.cleanup_old_sessions(max_age_hours=24)
        after_count = conversation_manager.get_session_stats()["total_sessions"]
        
        return {
            "status": "success",
            "conversations_cleaned": cleaned,
            "remaining_conversations": after_count
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.get("/restaurants")
async def get_restaurants():
    """Get all configured restaurants"""
    try:
        restaurants = restaurant_manager.get_all_restaurants()
        return {
            "status": "success",
            "restaurants": {
                phone_id: {
                    "name": config['name'],
                    "id": config['id'],
                    "supported_order_types": config.get('supported_order_types', []),
                    "delivery_zones": config.get('delivery_zones', []),
                    "locations": config.get('locations', [])
                }
                for phone_id, config in restaurants.items()
            }
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.post("/test-restaurant")
async def test_restaurant(
    phone_number_id: str,
    customer_phone: str = "521234567890",
    message: str = "Hola, quiero ordenar"
):
    """Test a specific restaurant agent"""
    try:
        if not restaurant_manager.is_valid_phone_number_id(phone_number_id):
            raise HTTPException(status_code=400, detail="Invalid phone number ID")
        
        restaurant = restaurant_manager.get_restaurant_by_phone_id(phone_number_id)
        
        # Normalize phone number for consistent session management
        normalized_phone = normalize_phone_for_session_key(customer_phone)
        
        # Get or create agent session
        agent = await conversation_manager.get_or_create_session(
            normalized_phone, phone_number_id
        )
        
        # Process test message
        response = await agent.process_message(message)
        
        # Save session
        await conversation_manager.save_session(normalized_phone, phone_number_id, agent)
        
        return {
            "status": "success",
            "restaurant": restaurant['name'] if restaurant else "Unknown",
            "phone_number_id": phone_number_id,
            "customer_phone": normalized_phone,
            "message": message,
            "response": response
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.get("/test-config")
async def test_configuration():
    """Test the restaurant configuration"""
    try:
        stats = restaurant_manager.get_restaurant_stats()
        
        # Test each restaurant configuration
        test_results = {}
        for restaurant_id, restaurant_data in stats["restaurants"].items():
            restaurant = restaurant_manager.get_restaurant_by_id(restaurant_id)
            
            test_results[restaurant_id] = {
                "name": restaurant['name'] if restaurant else "Unknown",
                "phone_number_id": restaurant['phone_number_id'] if restaurant else "Unknown",
                "menu_loaded": restaurant and 'menu_data' in restaurant,
                "menu_items": restaurant_data["menu_items_count"],
                "modifiers": restaurant_data["modifiers_count"],
                "locations": restaurant_data["locations_count"],
                "order_types": restaurant.get('supported_order_types', []) if restaurant else [],
                "delivery_zones": restaurant.get('delivery_zones', []) if restaurant else []
            }
        
        return {
            "status": "success",
            "configuration_test": test_results,
            "total_restaurants": stats["total_restaurants"]
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.get("/conversations")
async def get_all_conversations():
    """Get all active conversations with full details"""
    try:
        conversations = []
        for session_key, session_data in conversation_manager.sessions.items():
            phone_number, phone_number_id = session_key.split(":")
            restaurant = restaurant_manager.get_restaurant_by_phone_id(phone_number_id)
            
            call_state = session_data.get("call_state", {})
            
            conversations.append({
                "session_key": session_key,
                "phone_number": phone_number,
                "restaurant": restaurant['name'] if restaurant else "Unknown",
                "last_activity": session_data.get("last_activity"),
                "order_state": {
                    "items_count": len(call_state.get("items", [])),
                    "items": call_state.get("items", []),
                    "customer_name": call_state.get("user_name"),
                    "payment_status": call_state.get("payment_status"),
                    "payment_id": call_state.get("payment_id"),
                    "order_total": call_state.get("order_total")
                },
                "conversation_log": call_state.get("conversation_log", [])  # All messages
            })
        
        return {
            "status": "success",
            "total_conversations": len(conversations),
            "conversations": conversations
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.get("/conversations/{phone_number}")
async def get_conversation_by_phone(phone_number: str):
    """Get conversation details for a specific phone number"""
    try:
        # Find all sessions for this phone number
        phone_sessions = {}
        for session_key, session_data in conversation_manager.sessions.items():
            if session_key.startswith(f"{phone_number}:"):
                _, phone_number_id = session_key.split(":")
                restaurant = restaurant_manager.get_restaurant_by_phone_id(phone_number_id)
                
                phone_sessions[restaurant['name'] if restaurant else phone_number_id] = {
                    "session_key": session_key,
                    "session_data": session_data
                }
        
        if not phone_sessions:
            raise HTTPException(status_code=404, detail="No conversations found for this phone number")
        
        return {
            "status": "success",
            "phone_number": phone_number,
            "restaurants_with_conversations": list(phone_sessions.keys()),
            "sessions": phone_sessions
        }
    except HTTPException:
        raise
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.delete("/conversations/{phone_number}")
async def delete_conversation(phone_number: str, restaurant_id: Optional[str] = None):
    """Delete conversation(s) for a phone number"""
    try:
        deleted = []
        
        if restaurant_id:
            # Delete specific restaurant conversation
            restaurant = restaurant_manager.get_restaurant_by_id(restaurant_id)
            if restaurant:
                session_key = f"{phone_number}:{restaurant['phone_number_id']}"
                if session_key in conversation_manager.sessions:
                    del conversation_manager.sessions[session_key]
                    deleted.append(session_key)
        else:
            # Delete all conversations for this phone number
            to_delete = []
            for session_key in conversation_manager.sessions:
                if session_key.startswith(f"{phone_number}:"):
                    to_delete.append(session_key)
            
            for session_key in to_delete:
                del conversation_manager.sessions[session_key]
                deleted.append(session_key)
        
        if deleted:
            conversation_manager._save_sessions()
            
        return {
            "status": "success",
            "deleted_sessions": deleted,
            "deleted_count": len(deleted)
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.delete("/conversations")
async def delete_all_conversations():
    """Delete ALL conversations - use with caution!"""
    try:
        count = len(conversation_manager.sessions)
        conversation_manager.sessions.clear()
        conversation_manager._save_sessions()
        
        return {
            "status": "success",
            "message": "All conversations deleted",
            "deleted_count": count
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.get("/conversations/{phone_number}/tools")
async def get_conversation_tools(phone_number: str):
    """Get detailed tool call history for a phone number"""
    try:
        # Find sessions for this phone number
        phone_sessions = {}
        for session_key, session_data in conversation_manager.sessions.items():
            if session_key.startswith(f"{phone_number}:"):
                _, phone_number_id = session_key.split(":")
                restaurant = restaurant_manager.get_restaurant_by_phone_id(phone_number_id)
                
                call_state = session_data.get("call_state", {})
                
                # Format conversation with tool calls
                conversation_with_tools = []
                conversation_log = call_state.get("conversation_log", [])
                recent_tool_calls = call_state.get("recent_tool_calls", [])
                
                # Merge conversation and tool calls by timestamp
                all_events = []
                
                for msg in conversation_log:
                    all_events.append({
                        "type": "message",
                        "timestamp": msg.get("timestamp"),
                        "speaker": msg.get("speaker"),
                        "content": msg.get("message"),
                        "data": msg
                    })
                
                for tool in recent_tool_calls:
                    all_events.append({
                        "type": "tool_call",
                        "timestamp": tool.get("timestamp"),
                        "tool": tool.get("tool"),
                        "result": tool.get("result"),
                        "data": tool
                    })
                
                # Sort by timestamp
                all_events.sort(key=lambda x: x.get("timestamp", ""))
                
                phone_sessions[restaurant['name'] if restaurant else phone_number_id] = {
                    "session_key": session_key,
                    "current_state": {
                        "items": call_state.get("items", []),
                        "customer_name": call_state.get("user_name"),
                        "payment_status": call_state.get("payment_status"),
                        "payment_id": call_state.get("payment_id"),
                        "order_total": call_state.get("order_total"),
                        "delivery_address": call_state.get("delivery_address")
                    },
                    "conversation_with_tools": all_events
                }
        
        if not phone_sessions:
            raise HTTPException(status_code=404, detail="No conversations found for this phone number")
        
        return {
            "status": "success",
            "phone_number": phone_number,
            "sessions": phone_sessions
        }
    except HTTPException:
        raise
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.get("/restaurants/{restaurant_id}/conversations")
async def get_conversations_by_restaurant(restaurant_id: str):
    """Get all conversations for a specific restaurant"""
    try:
        restaurant = restaurant_manager.get_restaurant_by_id(restaurant_id)
        if not restaurant:
            raise HTTPException(status_code=404, detail=f"Restaurant '{restaurant_id}' not found")
        
        phone_number_id = restaurant['phone_number_id']
        conversations = []
        
        for session_key, session_data in conversation_manager.sessions.items():
            # Check if this session belongs to the restaurant
            if session_key.endswith(f":{phone_number_id}"):
                phone_number, _ = session_key.split(":")
                call_state = session_data.get("call_state", {})
                
                conversations.append({
                    "session_key": session_key,
                    "phone_number": phone_number,
                    "restaurant": restaurant['name'],
                    "restaurant_id": restaurant_id,
                    "last_activity": session_data.get("last_activity"),
                    "order_state": {
                        "items_count": len(call_state.get("items", [])),
                        "items": call_state.get("items", []),
                        "customer_name": call_state.get("user_name"),
                        "order_type": call_state.get("order_type"),
                        "delivery_address": call_state.get("delivery_address"),
                        "payment_status": call_state.get("payment_status"),
                        "payment_id": call_state.get("payment_id"),
                        "order_total": call_state.get("order_total")
                    },
                    "conversation_log": call_state.get("conversation_log", [])
                })
        
        return {
            "status": "success",
            "restaurant": restaurant['name'],
            "restaurant_id": restaurant_id,
            "total_conversations": len(conversations),
            "conversations": conversations
        }
    except HTTPException:
        raise
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.delete("/restaurants/{restaurant_id}/conversations")
async def delete_conversations_by_restaurant(restaurant_id: str):
    """Delete all conversations for a specific restaurant"""
    try:
        restaurant = restaurant_manager.get_restaurant_by_id(restaurant_id)
        if not restaurant:
            raise HTTPException(status_code=404, detail=f"Restaurant '{restaurant_id}' not found")
        
        phone_number_id = restaurant['phone_number_id']
        deleted_sessions = []
        
        # Find all sessions for this restaurant
        to_delete = []
        for session_key in conversation_manager.sessions:
            if session_key.endswith(f":{phone_number_id}"):
                to_delete.append(session_key)
        
        # Delete the sessions
        for session_key in to_delete:
            del conversation_manager.sessions[session_key]
            deleted_sessions.append(session_key)
        
        if deleted_sessions:
            conversation_manager._save_sessions()
        
        return {
            "status": "success",
            "restaurant": restaurant['name'],
            "restaurant_id": restaurant_id,
            "deleted_sessions": deleted_sessions,
            "deleted_count": len(deleted_sessions)
        }
    except HTTPException:
        raise
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.delete("/restaurants/{restaurant_id}/conversations/{phone_number}")
async def delete_specific_conversation_by_restaurant(restaurant_id: str, phone_number: str):
    """Delete a specific conversation for a restaurant"""
    try:
        restaurant = restaurant_manager.get_restaurant_by_id(restaurant_id)
        if not restaurant:
            raise HTTPException(status_code=404, detail=f"Restaurant '{restaurant_id}' not found")
        
        phone_number_id = restaurant['phone_number_id']
        session_key = f"{phone_number}:{phone_number_id}"
        
        if session_key not in conversation_manager.sessions:
            raise HTTPException(status_code=404, detail=f"No conversation found for phone number '{phone_number}' in restaurant '{restaurant['name']}'")
        
        del conversation_manager.sessions[session_key]
        conversation_manager._save_sessions()
        
        return {
            "status": "success",
            "restaurant": restaurant['name'],
            "restaurant_id": restaurant_id,
            "phone_number": phone_number,
            "deleted_session": session_key
        }
    except HTTPException:
        raise
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.get("/test-phone-normalization")
async def test_phone_normalization():
    """Test endpoint to demonstrate phone number normalization"""
    
    test_numbers = [
        "+52 834 287 0544",      # Real Mexican mobile
        "52 834 287 0544",       # With country code
        "52-834-287-0544",       # With dashes
        "(52) 834 287 0544",     # With parentheses
        "528342870544",          # Compact format
        528342870544,            # Integer format
        "834 287 0544",          # Mexican mobile (assumes +52)
        "811 605 6082",          # Another Mexican mobile
        "+52 1 834 287 0544",    # With "1" after country code (should remove)
        "52 1 834 287 0544",     # With "1" after country code (should remove)
        "+1 650-253-0000",       # US Google HQ
        "1 650 253 0000",        # US with country code
        "+44 20 7031 3000",      # UK London number
        "44 20 7031 3000",       # UK with country code
    ]
    
    results = []
    for phone in test_numbers:
        # Also test our session key normalization
        session_key = normalize_phone_for_session_key(phone)
        
        results.append({
            "original": phone,
            "session_key": session_key,
        })
    
    return {
        "status": "success",
        "message": "Phone normalization test results using reliable utility",
        "results": results
    }


@router.get("/test-baml-logging")
async def test_baml_logging():
    """Test endpoint to verify BAML logging configuration"""
    try:
        # Check environment variables
        baml_log = os.getenv("BAML_LOG", "NOT_SET")
        baml_json = os.getenv("BAML_LOG_JSON_MODE", "NOT_SET")
        baml_max_length = os.getenv("BAML_LOG_MAX_CHUNK_LENGTH", "NOT_SET")
        
        # Try to import BAML config
        baml_config_available = False
        baml_py_available = False
        
        try:
            from baml_client.config import set_log_level, get_log_level
            current_level = get_log_level()
            baml_config_available = True
        except ImportError:
            pass
            
        try:
            from baml_py.logging import get_log_level as baml_get_log_level
            baml_py_available = True
        except ImportError:
            pass
        
        return {
            "status": "success",
            "message": "BAML logging configuration status",
            "environment_variables": {
                "BAML_LOG": baml_log,
                "BAML_LOG_JSON_MODE": baml_json,
                "BAML_LOG_MAX_CHUNK_LENGTH": baml_max_length
            },
            "baml_client_config": {
                "available": baml_config_available,
                "current_level": current_level if baml_config_available else "N/A"
            },
            "baml_py_logging": {
                "available": baml_py_available
            }
        }
        
    except Exception as e:
        return {
            "status": "error",
            "message": f"Error testing BAML logging: {str(e)}"
        }


# ============================================================================
# AGENT MANAGEMENT ENDPOINTS
# ============================================================================

@router.get("/restaurants/{restaurant_id}/status")
async def get_restaurant_agent_status(restaurant_id: str):
    """Get current agent status for a specific restaurant"""
    try:
        restaurant = restaurant_manager.get_restaurant_by_id(restaurant_id)
        if not restaurant:
            print(f"Restaurant '{restaurant_id}' not found!!!!!")
            raise HTTPException(status_code=408, detail=f"Restaurant '{restaurant_id}' not found")
        
        # Check if restaurant is open based on current time and schedule
        is_open, hours_str = is_restaurant_open(restaurant)
        
        # Get agent on/off status
        agent_on_service = restaurant.get("agent_on_service", True)
        
        # Final agent status: only active if manually on AND store is open
        agent_is_active = agent_on_service and is_open
        
        return {
            "restaurant_id": restaurant_id,
            "restaurant_name": restaurant["name"],
            "agent_on_service": agent_on_service,
            "store_open": is_open,
            "agent_is_active": agent_is_active,
            "current_time": datetime.now().isoformat(),
            "timezone": restaurant.get("timezone", "America/Mexico_City"),
            "operating_hours": restaurant.get("operating_hours", {}),
            "formatted_hours": hours_str
        }
        
    except HTTPException:
        raise
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.post("/restaurants/{restaurant_id}/agent-status")
async def update_restaurant_agent_status(restaurant_id: str, request: Request):
    """Update agent on/off status for a specific restaurant"""
    try:
        restaurant = restaurant_manager.get_restaurant_by_id(restaurant_id)
        if not restaurant:
            raise HTTPException(status_code=404, detail=f"Restaurant '{restaurant_id}' not found")
        
        payload = await request.json()
        agent_on_service = payload.get("agent_on_service")
        
        if agent_on_service is None:
            raise HTTPException(status_code=400, detail="Missing 'agent_on_service' field")
        
        if not isinstance(agent_on_service, bool):
            raise HTTPException(status_code=400, detail="'agent_on_service' must be a boolean")
        
        # Log the change
        old_status = restaurant.get("agent_on_service", True)
        print(f"🤖 AGENT STATUS UPDATE: {restaurant['name']} ({restaurant_id})")
        print(f"   Previous agent_on_service: {old_status}")
        print(f"   New agent_on_service: {agent_on_service}")
        print(f"   Change: {'ENABLED' if agent_on_service and not old_status else 'DISABLED' if not agent_on_service and old_status else 'NO CHANGE'}")
        
        # Update the restaurant configuration
        restaurant["agent_on_service"] = agent_on_service
        
        # Save to the JSON file
        restaurant_manager._save_restaurants()
        print(f"   ✅ Configuration saved to file")
        
        # Check current status
        is_open, _ = is_restaurant_open(restaurant)
        agent_is_active = agent_on_service and is_open
        print(f"   Current store_open: {is_open}")
        print(f"   Final agent_is_active: {agent_is_active}")
        
        return {
            "status": "success",
            "message": f"Agent status updated for {restaurant['name']}",
            "restaurant_id": restaurant_id,
            "restaurant_name": restaurant["name"],
            "agent_on_service": agent_on_service,
            "store_open": is_open,
            "agent_is_active": agent_is_active,
            "updated_at": datetime.now().isoformat()
        }
        
    except HTTPException:
        raise
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.post("/restaurants/{restaurant_id}/schedule")
async def update_restaurant_schedule(restaurant_id: str, request: Request):
    """Update operating hours schedule for a specific restaurant"""
    try:
        restaurant = restaurant_manager.get_restaurant_by_id(restaurant_id)
        if not restaurant:
            raise HTTPException(status_code=404, detail=f"Restaurant '{restaurant_id}' not found")
        
        payload = await request.json()
        timezone = payload.get("timezone")
        schedule = payload.get("schedule")
        
        if not timezone:
            raise HTTPException(status_code=400, detail="Missing 'timezone' field")
        if not schedule:
            raise HTTPException(status_code=400, detail="Missing 'schedule' field")
        
        # Validate schedule format
        required_days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
        for day in required_days:
            if day not in schedule:
                raise HTTPException(status_code=400, detail=f"Missing schedule for {day}")
            
            day_schedule = schedule[day]
            if day_schedule is not None:
                if not isinstance(day_schedule, dict):
                    raise HTTPException(status_code=400, detail=f"Invalid schedule format for {day}")
                
                start = day_schedule.get("start")
                end = day_schedule.get("end")
                
                if start is not None and not isinstance(start, str):
                    raise HTTPException(status_code=400, detail=f"Invalid start time format for {day}")
                if end is not None and not isinstance(end, str):
                    raise HTTPException(status_code=400, detail=f"Invalid end time format for {day}")
                
                # Validate time format (HH:MM)
                if start and not re.match(r"^([01]?[0-9]|2[0-3]):[0-5][0-9]$", start):
                    raise HTTPException(status_code=400, detail=f"Invalid start time format for {day}. Use HH:MM format")
                if end and not re.match(r"^([01]?[0-9]|2[0-3]):[0-5][0-9]$", end):
                    raise HTTPException(status_code=400, detail=f"Invalid end time format for {day}. Use HH:MM format")
        
        # Convert schedule format to match existing structure
        operating_hours = {}
        for day, day_schedule in schedule.items():
            if day_schedule is None:
                operating_hours[day] = {"open": None, "close": None}
            else:
                operating_hours[day] = {
                    "open": day_schedule.get("start"),
                    "close": day_schedule.get("end")
                }
        
        # Log the changes
        old_timezone = restaurant.get("timezone", "America/Mexico_City")
        old_operating_hours = restaurant.get("operating_hours", {})
        
        print(f"📅 SCHEDULE UPDATE: {restaurant['name']} ({restaurant_id})")
        print(f"   Previous timezone: {old_timezone}")
        print(f"   New timezone: {timezone}")
        print(f"   Timezone changed: {'YES' if old_timezone != timezone else 'NO'}")
        
        # Log schedule changes
        schedule_changes = []
        for day in required_days:
            old_hours = old_operating_hours.get(day, {})
            new_hours = operating_hours.get(day, {})
            old_str = f"{old_hours.get('open', 'None')}-{old_hours.get('close', 'None')}"
            new_str = f"{new_hours.get('open', 'None')}-{new_hours.get('close', 'None')}"
            if old_str != new_str:
                schedule_changes.append(f"{day}: {old_str} → {new_str}")
        
        if schedule_changes:
            print(f"   Schedule changes:")
            for change in schedule_changes:
                print(f"     - {change}")
        else:
            print(f"   Schedule changes: NO CHANGES")
        
        # Update the restaurant configuration
        restaurant["timezone"] = timezone
        restaurant["operating_hours"] = operating_hours
        
        # Save to the JSON file
        restaurant_manager._save_restaurants()
        print(f"   ✅ Configuration saved to file")
        
        # Check current status after update
        is_open, hours_str = is_restaurant_open(restaurant)
        agent_on_service = restaurant.get("agent_on_service", True)
        agent_is_active = agent_on_service and is_open
        print(f"   Current store_open: {is_open}")
        print(f"   Agent_on_service: {agent_on_service}")
        print(f"   Final agent_is_active: {agent_is_active}")
        
        return {
            "status": "success",
            "message": f"Schedule updated for {restaurant['name']}",
            "restaurant_id": restaurant_id,
            "restaurant_name": restaurant["name"],
            "timezone": timezone,
            "operating_hours": operating_hours,
            "agent_on_service": agent_on_service,
            "store_open": is_open,
            "agent_is_active": agent_is_active,
            "updated_at": datetime.now().isoformat()
        }
        
    except HTTPException:
        raise
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.get("/restaurants/{restaurant_id}/schedule")
async def get_restaurant_schedule(restaurant_id: str):
    """Get current operating hours schedule and agent status for a specific restaurant"""
    try:
        restaurant = restaurant_manager.get_restaurant_by_id(restaurant_id)
        if not restaurant:
            raise HTTPException(status_code=404, detail=f"Restaurant '{restaurant_id}' not found")
        
        # Convert to the format expected by the API
        operating_hours = restaurant.get("operating_hours", {})
        schedule = {}
        
        for day, hours in operating_hours.items():
            if hours.get("open") is None and hours.get("close") is None:
                schedule[day] = None
            else:
                schedule[day] = {
                    "start": hours.get("open"),
                    "end": hours.get("close")
                }
        
        # Get agent status information
        is_open, hours_str = is_restaurant_open(restaurant)
        agent_on_service = restaurant.get("agent_on_service", True)
        agent_is_active = agent_on_service and is_open
        
        return {
            "status": "success",
            "restaurant_id": restaurant_id,
            "restaurant_name": restaurant["name"],
            "timezone": restaurant.get("timezone", "America/Mexico_City"),
            "schedule": schedule,
            "agent_on_service": agent_on_service,
            "store_open": is_open,
            "agent_is_active": agent_is_active,
            "current_time": datetime.now().isoformat(),
            "formatted_hours": hours_str
        }
        
    except HTTPException:
        raise
    except Exception as e:
        return {"status": "error", "message": str(e)}


# ============================================================================
# CANCELLATION TIMEOUT ENDPOINTS
# ============================================================================

@router.get("/restaurants/{restaurant_id}/cancellation-timeout")
async def get_restaurant_cancellation_timeout(restaurant_id: str):
    """Get current cancellation timeout for a restaurant"""
    try:
        restaurant = restaurant_manager.get_restaurant_by_id(restaurant_id)
        if not restaurant:
            raise HTTPException(status_code=404, detail=f"Restaurant '{restaurant_id}' not found")
        
        max_cancellation_minutes = restaurant.get("max_cancellation_minutes", 30)
        
        return {
            "status": "success",
            "restaurant_id": restaurant_id,
            "restaurant_name": restaurant["name"],
            "max_cancellation_minutes": max_cancellation_minutes,
            "description": f"Orders can be cancelled within {max_cancellation_minutes} minutes of being placed"
        }
        
    except HTTPException:
        raise
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.post("/restaurants/{restaurant_id}/cancellation-timeout")
async def update_restaurant_cancellation_timeout(restaurant_id: str, request: Request):
    """Update cancellation timeout for a specific restaurant"""
    try:
        restaurant = restaurant_manager.get_restaurant_by_id(restaurant_id)
        if not restaurant:
            raise HTTPException(status_code=404, detail=f"Restaurant '{restaurant_id}' not found")
        
        payload = await request.json()
        max_cancellation_minutes = payload.get("max_cancellation_minutes")
        
        if max_cancellation_minutes is None:
            raise HTTPException(status_code=400, detail="Missing 'max_cancellation_minutes' field")
        
        if not isinstance(max_cancellation_minutes, int) or max_cancellation_minutes < 0:
            raise HTTPException(status_code=400, detail="'max_cancellation_minutes' must be a positive integer")
        
        # Log the change
        old_timeout = restaurant.get("max_cancellation_minutes", 30)
        print(f"⏰ CANCELLATION TIMEOUT UPDATE: {restaurant['name']} ({restaurant_id})")
        print(f"   Previous max_cancellation_minutes: {old_timeout}")
        print(f"   New max_cancellation_minutes: {max_cancellation_minutes}")
        print(f"   Change: {old_timeout} → {max_cancellation_minutes} minutes")
        print(f"   Impact: Orders can now be cancelled within {max_cancellation_minutes} minutes of being placed")
        
        # Update the restaurant configuration
        restaurant["max_cancellation_minutes"] = max_cancellation_minutes
        
        # Save to the JSON file
        restaurant_manager._save_restaurants()
        print(f"✅ Configuration saved to file")
        
        return {
            "status": "success",
            "message": f"Cancellation timeout updated for {restaurant['name']}",
            "restaurant_id": restaurant_id,
            "restaurant_name": restaurant["name"],
            "max_cancellation_minutes": max_cancellation_minutes,
            "description": f"Orders can now be cancelled within {max_cancellation_minutes} minutes of being placed",
            "updated_at": datetime.now().isoformat()
        }
        
    except HTTPException:
        raise
    except Exception as e:
        return {"status": "error", "message": str(e)}