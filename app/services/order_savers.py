"""
Order Savers - Restaurant-specific order saving functions
Each restaurant has its own POS system integration
"""
import json
import uuid
import logging
from datetime import datetime
from typing import Dict, Any
from pathlib import Path

logger = logging.getLogger(__name__)


async def save_rocket_pizza_order(validated_order: Dict[str, Any], phone_number: str, conversation_history: list) -> str:
    """
    Save order for Rocket Pizza Co POS system
    """
    try:
        # Generate order ID
        order_id = f"RP-{str(uuid.uuid4())[:8].upper()}"
        
        # Rocket Pizza specific order format
        rocket_order = {
            "order_id": order_id,
            "timestamp": datetime.now().isoformat(),
            "restaurant": "Rocket Pizza Co",
            "pos_system": "rocket_pizza_pos",
            
            # Customer info
            "customer": {
                "name": validated_order["customer_name"],
                "phone": validated_order["customer_phone"],
                "order_type": validated_order["order_type"]
            },
            
            # Order details
            "items": validated_order["items"],
            "total_mxn": validated_order["total"],
            "order_type": validated_order["order_type"],
            
            # Delivery info if applicable
            "delivery_address": validated_order.get("delivery_address"),
            
            # Metadata
            "source": "whatsapp",
            "conversation_history": conversation_history,
            "status": "pending_confirmation"
        }
        
        # Save to local file (backup)
        orders_dir = Path("orders/rocket_pizza")
        orders_dir.mkdir(parents=True, exist_ok=True)
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"rocket_order_{timestamp}_{order_id}.json"
        filepath = orders_dir / filename
        
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(rocket_order, f, indent=2, ensure_ascii=False)
        
        logger.info(f"✅ Rocket Pizza order {order_id} saved to {filepath}")
        
        # TODO: Integrate with Rocket Pizza POS API
        # Example API integration:
        # async with httpx.AsyncClient() as client:
        #     response = await client.post(
        #         "https://api.rocketpizza.com/v1/orders",
        #         json=rocket_order,
        #         headers={"Authorization": f"Bearer {ROCKET_PIZZA_API_KEY}"}
        #     )
        #     if response.status_code == 201:
        #         logger.info(f"Order {order_id} sent to Rocket Pizza POS")
        #     else:
        #         logger.error(f"Failed to send order to Rocket Pizza POS: {response.text}")
        
        return order_id
        
    except Exception as e:
        logger.error(f"❌ Error saving Rocket Pizza order: {e}")
        return f"ERROR-{str(uuid.uuid4())[:8].upper()}"


async def save_todo_empanadas_order(validated_order: Dict[str, Any], phone_number: str, conversation_history: list) -> str:
    """
    Save order for Todo Empanadas POS system
    """
    try:
        # Generate order ID
        order_id = f"TE-{str(uuid.uuid4())[:8].upper()}"
        
        # Todo Empanadas specific order format
        empanadas_order = {
            "order_id": order_id,
            "timestamp": datetime.now().isoformat(),
            "restaurant": "Todo Empanadas",
            "pos_system": "todo_empanadas_pos",
            
            # Customer info
            "cliente": {
                "nombre": validated_order["customer_name"],
                "telefono": validated_order["customer_phone"],
                "tipo_pedido": validated_order["order_type"]
            },
            
            # Order details in Spanish format
            "pedido": {
                "items": validated_order["items"],
                "total_pesos": validated_order["total"],
                "tipo_entrega": validated_order["order_type"],
                "direccion_entrega": validated_order.get("delivery_address"),
                "notas_especiales": "Pedido via WhatsApp"
            },
            
            # Metadata
            "origen": "whatsapp",
            "conversacion": conversation_history,
            "estado": "pendiente"
        }
        
        # Save to local file (backup)
        orders_dir = Path("orders/todo_empanadas")
        orders_dir.mkdir(parents=True, exist_ok=True)
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"empanadas_order_{timestamp}_{order_id}.json"
        filepath = orders_dir / filename
        
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(empanadas_order, f, indent=2, ensure_ascii=False)
        
        logger.info(f"✅ Todo Empanadas order {order_id} saved to {filepath}")
        
        # TODO: Integrate with Todo Empanadas POS API
        # Example API integration:
        # async with httpx.AsyncClient() as client:
        #     response = await client.post(
        #         "https://api.todoempanadas.com/v1/pedidos",
        #         json=empanadas_order,
        #         headers={"Authorization": f"Bearer {TODO_EMPANADAS_API_KEY}"}
        #     )
        #     if response.status_code == 200:
        #         logger.info(f"Order {order_id} sent to Todo Empanadas POS")
        #     else:
        #         logger.error(f"Failed to send order to Todo Empanadas POS: {response.text}")
        
        return order_id
        
    except Exception as e:
        logger.error(f"❌ Error saving Todo Empanadas order: {e}")
        return f"ERROR-{str(uuid.uuid4())[:8].upper()}"


async def save_dominos_order(validated_order: Dict[str, Any], phone_number: str, conversation_history: list) -> str:
    """
    Save order for Domino's POS system
    """
    try:
        # Generate order ID
        order_id = f"DOM-{str(uuid.uuid4())[:8].upper()}"
        
        # Domino's specific order format
        dominos_order = {
            "order_id": order_id,
            "timestamp": datetime.now().isoformat(),
            "restaurant": "Domino's",
            "pos_system": "dominos_pos",
            
            # Customer info in Domino's format
            "customer_info": {
                "name": validated_order["customer_name"],
                "phone": validated_order["customer_phone"],
                "service_type": validated_order["order_type"]
            },
            
            # Order details
            "order_details": {
                "items": [
                    {
                        "product_id": item["item_id"],
                        "quantity": item["quantity"],
                        "modifiers": item.get("modifiers", []),
                        "unit_price": item["price"] / item["quantity"],
                        "total_price": item["price"]
                    }
                    for item in validated_order["items"]
                ],
                "subtotal": validated_order["total"],
                "tax": 0,  # Tax calculation if needed
                "total": validated_order["total"],
                "service_type": validated_order["order_type"]
            },
            
            # Delivery info
            "delivery_info": {
                "address": validated_order.get("delivery_address"),
                "estimated_time": "30-45 minutes" if validated_order["order_type"] == "delivery" else "20-30 minutes"
            },
            
            # Metadata
            "source": "whatsapp",
            "conversation_log": conversation_history,
            "status": "received"
        }
        
        # Save to local file (backup)
        orders_dir = Path("orders/dominos")
        orders_dir.mkdir(parents=True, exist_ok=True)
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"dominos_order_{timestamp}_{order_id}.json"
        filepath = orders_dir / filename
        
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(dominos_order, f, indent=2, ensure_ascii=False)
        
        logger.info(f"✅ Domino's order {order_id} saved to {filepath}")
        
        # TODO: Integrate with Domino's POS API
        # Example API integration:
        # async with httpx.AsyncClient() as client:
        #     response = await client.post(
        #         "https://api.dominos.com/v1/orders",
        #         json=dominos_order,
        #         headers={
        #             "Authorization": f"Bearer {DOMINOS_API_KEY}",
        #             "Content-Type": "application/json"
        #         }
        #     )
        #     if response.status_code == 201:
        #         logger.info(f"Order {order_id} sent to Domino's POS")
        #     else:
        #         logger.error(f"Failed to send order to Domino's POS: {response.text}")
        
        return order_id
        
    except Exception as e:
        logger.error(f"❌ Error saving Domino's order: {e}")
        return f"ERROR-{str(uuid.uuid4())[:8].upper()}"


def get_order_confirmation_message(restaurant_name: str, order_id: str, total: float, order_type: str) -> str:
    """
    Get restaurant-specific order confirmation message
    """
    messages = {
        "Rocket Pizza Co": f"🚀 ¡Tu orden está lista para despegar! 🍕\n\n📋 Número de orden: {order_id}\n💰 Total: ${total:.2f}\n\n{'🚗 Tu pizza llegará en 30-45 minutos' if order_type == 'delivery' else '📍 Pasa a recoger en 20-30 minutos'}\n\n¡Gracias por elegir Rocket Pizza Co! 🚀",
        
        "Todo Empanadas": f"🥟 ¡Tu pedido de empanadas está confirmado! 🇦🇷\n\n📋 Número de orden: {order_id}\n💰 Total: ${total:.2f}\n\n{'🚗 Tus empanadas llegan en 30-45 minutos' if order_type == 'delivery' else '📍 Pasa a recoger en 20-30 minutos'}\n\n¡Gracias por elegir Todo Empanadas! 🥟",
        
        "Domino's": f"🍕 ¡Tu orden de Domino's está confirmada! ✅\n\n📋 Número de orden: {order_id}\n💰 Total: ${total:.2f}\n\n{'🚗 Tu pizza llega en 30-45 minutos' if order_type == 'delivery' else '📍 Lista para recoger en 20-30 minutos'}\n\n¡Gracias por elegir Domino's! 🍕"
    }
    
    return messages.get(restaurant_name, f"✅ ¡Orden confirmada!\n\n📋 Número: {order_id}\n💰 Total: ${total:.2f}\n\n¡Gracias por tu preferencia!")