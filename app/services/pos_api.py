"""
POS API Integration - Mock functions for Rocket Pizza POS system
"""
import aiohttp
import os
import uuid
import logging
from typing import Dict, Any, Optional
from datetime import datetime
import asyncio

from app.services.whatsapp_agent_v3 import CallState

logger = logging.getLogger(__name__)

async def generate_payment_link(order_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Generate payment link from PideDirecto API
    """
    api_key = os.getenv("PIDEDIRECTO_API_KEY")
    if not api_key:
        logger.error("PIDEDIRECTO_API_KEY not set - cannot create payment link")
        return {"success": False, "error": "PIDEDIRECTO_API_KEY not set"}

    url = "https://api.pidedirecto.mx/pidedirectoexternal/createPaymentLink"
    headers = {
        "x-api-key": api_key,
        "Content-Type": "application/json"
    }
    data = {
        "storeId": "5f60c58c-12ca-4fc9-8184-f663fa9baf00",
        "amount": order_data["total"]
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, headers=headers, json=data) as response:
                response_json = await response.json()
                print(f"💳 PideDirecto payment link response: {response_json}")
                if response.status == 200 and "paymentLinkId" in response_json and "paymentLinkUrl" in response_json:
                    return {
                        "success": True,
                        "payment_id": response_json["paymentLinkId"],
                        "payment_link": response_json["paymentLinkUrl"],
                        "amount": order_data["total"]
                    }
                else:
                    logger.error(f"Error creating payment link from PideDirecto: {response_json}")
                    return {"success": False, "error": "PideDirecto API failed"}
    except Exception as e:
        logger.error(f"Exception calling PideDirecto payment link API: {e}")
        return {"success": False, "error": str(e)}


async def verify_payment_status(payment_id: str) -> Dict[str, Any]:
    """
    Verify payment status with Rocket Pizza POS API
    """
    try:
        # TODO: Uncomment when POS API is ready
        # async with httpx.AsyncClient() as client:
        #     response = await client.get(
        #         f"https://api.rocketpizza.com/v1/payments/{payment_id}/status",
        #         headers={"Authorization": f"Bearer {ROCKET_PIZZA_API_KEY}"}
        #     )
        #     if response.status_code == 200:
        #         pos_response = response.json()
        #         return {
        #             "success": True,
        #             "payment_id": payment_id,
        #             "status": pos_response["status"],  # "paid", "pending", "failed"
        #             "amount": pos_response["amount"],
        #             "paid_at": pos_response.get("paid_at")
        #         }
        #     else:
        #         logger.error(f"POS API payment verification failed: {response.text}")
        #         return {"success": False, "error": "POS API failed"}
        
        # Mock POS API response - simulate payment verification
        print(f"💳 [POS API] Verifying payment status for {payment_id}")
        await asyncio.sleep(0.2)  # Simulate API delay
        
        # For demo purposes, assume payment is always successful
        return {
            "success": True,
            "payment_id": payment_id,
            "status": "paid",
            "amount": 0,  # Would come from actual API
            "paid_at": datetime.now().isoformat()
        }
        
    except Exception as e:
        logger.error(f"❌ Error verifying payment: {e}")
        return {"success": False, "error": str(e)}


import os
import httpx
from typing import Dict, Any

async def send_order_to_pos(
    validated_order: Dict[str, Any],
    call_state: CallState
) -> Dict[str, Any]:
    """
    Routes the order to the appropriate POS system based on the restaurant.
    """
    # Get restaurant configuration to determine which POS to use
    from app.services.restaurant_manager import get_restaurant_manager
    
    restaurant_manager = get_restaurant_manager()
    phone_number_id = getattr(call_state, 'phone_number_id', None)
    
    if not phone_number_id:
        logger.error("No phone_number_id in call_state - cannot determine restaurant")
        return {"success": False, "error": "Cannot determine restaurant"}
    
    restaurant = restaurant_manager.get_restaurant_by_phone_id(phone_number_id)
    if not restaurant:
        logger.error(f"Unknown restaurant for phone_number_id: {phone_number_id}")
        return {"success": False, "error": "Unknown restaurant"}
    
    # Route to appropriate POS based on restaurant
    restaurant_id = restaurant.get('id')
    logger.info(f"Routing order to {restaurant_id} POS system")
    
    if restaurant_id == 'rocket_pizza':
        return await send_order_to_pidedirecto(validated_order, call_state, restaurant)
    elif restaurant_id == 'todo_empanadas':
        from app.services.todo_empanadas_pos import send_order_to_todo_empanadas
        return await send_order_to_todo_empanadas(validated_order, call_state)
    else:
        logger.error(f"No POS integration configured for restaurant: {restaurant_id}")
        return {"success": False, "error": f"No POS integration for {restaurant_id}"}


async def send_order_to_pidedirecto(
    validated_order: Dict[str, Any],
    call_state: CallState,
    restaurant: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Sends a validated order to the PideDirecto POS API (for Rocket Pizza).
    This function now handles both delivery and takeaway (pickup) orders.
    """
    api_key = os.getenv("PIDEDIRECTO_API_KEY")
    base_url = "https://api.pidedirecto.mx/pidedirectoexternal"

    if not api_key or not base_url:
        logger.error("PideDirecto API URL or Key is not configured in environment variables.")
        return {"success": False, "error": "API credentials not configured."}

    # 1. Format the items into a readable string for notes/instructions.
    items_list = []
    for item in validated_order.get('items', []):
        # Use the formatted description from the validator if available
        if 'formatted_description' in item and item['formatted_description']:
            items_list.append(f"{item['quantity']}x {item['item_name']} ({item['formatted_description']})")
        else:
            # Fallback to old method
            matching_item = next((i for i in call_state.items if i.item_id == item['item_id']), None)
            if matching_item and matching_item.description:
                items_list.append(f"{item['quantity']}x {item['item_name']} ({matching_item.description})")
            else:
                items_list.append(f"{item['quantity']}x {item['item_name']}")
    items_description = ", ".join(items_list)

    # 2. Calculate the final total cost.
    order_total = validated_order.get("total", 0)

    # 3. Generate a unique external ID for tracking.
    external_order_id = (
        f"RIKOMX-{call_state.user_phone}-{int(datetime.now().timestamp())}"
    )

    # 4. Build the request headers.
    headers = {"x-api-key": api_key, "Content-Type": "application/json"}

    # 5. Determine if it's a delivery or takeaway order and build payload accordingly.
    if call_state.order_type == "pickup":
        logger.info("📦 [POS API] Creating a Takeaway Order for PideDirecto")
        url = f"{base_url}/createTakeAwayOrder"
        payload = {
            "storeId": "5f60c58c-12ca-4fc9-8184-f663fa9baf00",
            "customerName": call_state.user_name,
            "customerPhoneNumber": call_state.user_phone,
            "paymentMethod": "CASH",
            "orderCost": f"{order_total:.2f}",
            "externalOrderId": external_order_id,
            "webhookUrl": "https://whatsapp-multi-restaurant-bot.fly.dev/",
            "notes": items_description,
        }
    else:  # Default to delivery
        logger.info("🚚 [POS API] Creating a Delivery Order for PideDirecto")
        url = f"{base_url}/createDeliveryOrder"
        payload = {
            "storeId": "5f60c58c-12ca-4fc9-8184-f663fa9baf00",
            "customerName": call_state.user_name,
            "customerPhoneNumber": call_state.user_phone,
            "customerAddress": {
                "location": {
                    "lat": getattr(call_state, "delivery_lat", None),
                    "lng": getattr(call_state, "delivery_lng", None),
                },
                "street": getattr(call_state, "formatted_address", None),
                "instructions": "",
            },
            "paymentMethod": "CASH",
            "orderCost": f"{order_total:.2f}",
            "pickupTime": None,
            "driverInstructions": "",
            "askDriverForOrderPhoto": False,
            "askDriverForSurvey": False,
            "externalOrderId": external_order_id,
            "webhookUrl": "https://whatsapp-multi-restaurant-bot.fly.dev/",
            "notes": items_description
        }

    try:
        async with httpx.AsyncClient() as client:
            logger.info(f"Sending order to PideDirecto POS ({call_state.order_type}): {payload}")
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()

            logger.info(f"PideDirecto POS response: {data}")
            return {
                "success": True,
                "order_id": data.get("orderId"),
                "tracking_url": data.get("trackingUrl")
            }
    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error sending order to POS: {e.response.status_code} - {e.response.text}")
        return {"success": False, "error": f"API Error: {e.response.status_code}"}
    except Exception as e:
        logger.error(f"Unexpected error sending order to POS: {e}", exc_info=True)
        return {"success": False, "error": "An unexpected error occurred."}