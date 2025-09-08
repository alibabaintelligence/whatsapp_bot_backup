"""
Todo Empanadas POS Integration
Handles order submission to Todo Empanadas' specific POS system
"""
import os
import json
import httpx
import logging
from datetime import datetime
from typing import Dict, Any, Optional
from pathlib import Path
import uuid
import asyncio
import groq
import re

logger = logging.getLogger(__name__)

# Todo Empanadas specific configuration
WANSOFT_BACKEND_URL = os.getenv("WANSOFT_BACKEND_URL", "https://todoempanadas-wansoft.fly.dev")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")


async def _log_confirmed_order(validated_order: Dict[str, Any]) -> None:
    """Log confirmed order to local file for backup and testing"""
    try:
        orders_dir = Path("orders/todo_empanadas/confirmed")
        orders_dir.mkdir(parents=True, exist_ok=True)
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        order_id = validated_order.get('order_id', 'unknown')
        filename = f"order_{order_id}_{timestamp}.json"
        filepath = orders_dir / filename
        
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(validated_order, f, ensure_ascii=False, indent=2)
        
        logger.info(f"Order {order_id} saved locally to {filepath}")
    except Exception as e:
        logger.error(f"Error saving order locally: {e}")


class TodoEmpanadasOrderValidator:
    """
    Order validator specific to Todo Empanadas format requirements.
    Uses Groq LLM to structure orders with combo components.
    """
    
    def __init__(self, menu_data: Dict[str, Any], groq_api_key: str):
        self.menu_data = menu_data
        self.groq_client = groq.Groq(api_key=groq_api_key)
        self.item_lookup = self._build_item_lookup()
    
    def _build_item_lookup(self) -> Dict[str, Any]:
        """Build a lookup dictionary for all menu items"""
        lookup = {}
        for category in self.menu_data.get('categories', []):
            for item in category.get('items', []):
                lookup[item['id']] = item
        return lookup
    
    async def validate_order(self, call_state: Any) -> Dict[str, Any]:
        """Validate and structure the order using LLM"""
        # Convert call_state to order status format
        order_status = {
            "user_name": call_state.user_name,
            "user_phone": call_state.user_phone,
            "order_type": getattr(call_state, 'order_type', 'pickup'),  # Default to pickup
            "delivery_address": getattr(call_state, 'delivery_address', None),
            "items": []
        }
        
        # Convert items to simple format for LLM
        for item in call_state.items:
            order_item = {
                "name": item.name,
                "quantity": item.quantity,
                "modifiers": item.modifier_ids if hasattr(item, 'modifier_ids') else []
            }
            order_status["items"].append(order_item)
        
        # Validate delivery address if order type is delivery
        if order_status["order_type"] == "delivery":
            address_validation = self._validate_delivery_address(order_status["delivery_address"])
            if not address_validation["valid"]:
                return {
                    "valid": False,
                    "errors": address_validation["errors"],
                    "validated_order": {}
                }
            # Store parsed address for use in order creation
            order_status["parsed_delivery_address"] = address_validation["parsed_address"]
        
        llm_structured_order = await self._get_structured_order_from_llm(order_status)
        
        if not llm_structured_order or "items" not in llm_structured_order:
            return {
                "valid": False,
                "errors": ["El sistema no pudo interpretar la orden."],
                "validated_order": {}
            }
        
        return self._verify_and_calculate_prices(llm_structured_order, order_status)
    
    async def _get_structured_order_from_llm(self, order_status: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Use Groq LLM to structure the order with combo components"""
        menu_str = self._format_menu_for_validation()
        order_str = json.dumps(order_status, ensure_ascii=False, indent=2)
        
        prompt = f"""Usted es un sistema experto en tomar órdenes para "Todo Empanadas". Su única tarea es convertir el siguiente resumen de conversación en un objeto JSON estructurado y preciso.

# MENÚ DISPONIBLE (Use estos IDs exactos)
{menu_str}

# RESUMEN DE LA ORDEN DEL CLIENTE
{order_str}

# SU TAREA
Convierta el RESUMEN DE LA ORDEN en un formato JSON.
- Haga coincidir cada artículo con su `item_id` exacto del menú.
- Para los combos, es CRÍTICO que liste las empanadas y refrescos elegidos dentro del campo `combo_components`.
- Use el `empanada_id` para las empanadas y `modifier_type`/`modifier_option` para los refrescos.
- NO calcule precios ni totales. Simplemente estructure la orden.

# FORMATO DE SALIDA REQUERIDO (JSON VÁLIDO Y NADA MÁS)
{{
  "items": [
    {{
      "item_id": "ID_del_combo_o_articulo",
      "quantity": 1,
      "modifiers": ["soda:ID_del_refresco"],
      "combo_components": [
        {{ "name": "Carne Picante", "empanada_id": "carne_picante", "type": "empanada" }},
        {{ "name": "Jamón con Queso", "empanada_id": "jamon_con_queso", "type": "empanada" }},
        {{ "name": "Sprite", "modifier_type": "soda", "modifier_option": "sprite", "type": "modifier" }}
      ]
    }}
  ]
}}

SOLO RESPONDE CON EL JSON, NO COMENTARIOS NI NADA MÁS."""
        
        try:
            response = await asyncio.get_event_loop().run_in_executor(
                None,
                lambda: self.groq_client.chat.completions.create(
                    model="mixtral-8x7b-32768",
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.0,
                    response_format={"type": "json_object"}
                )
            )
            
            result_text = (response.choices[0].message.content or "").strip()
            return json.loads(result_text)
            
        except Exception as e:
            logger.error(f"LLM structuring failed: {e}")
            return None
    
    def _format_menu_for_validation(self) -> str:
        """Format menu for LLM validation"""
        menu_str = ""
        for category in self.menu_data.get('categories', []):
            menu_str += f"\n# {category['name']}\n"
            for item in category.get('items', []):
                menu_str += f"- {item['id']}: {item['name']}\n"
        
        # Add modifiers
        if 'modifier_groups' in self.menu_data:
            for group in self.menu_data['modifier_groups']:
                menu_str += f"\n# {group['name']}\n"
                for item in group.get('items', []):
                    menu_str += f"- {item['id']}: {item['name']}\n"
        
        return menu_str
    
    def _validate_delivery_address(self, delivery_address: Optional[str]) -> Dict[str, Any]:
        """Validate delivery address for delivery orders - parse from formatted string"""
        if not delivery_address:
            return {
                "valid": False,
                "errors": ["Se requiere dirección de entrega para pedidos a domicilio."]
            }
        
        # Parse the formatted address string into components
        parsed_address = self._parse_formatted_address(delivery_address)
        
        if not parsed_address:
            return {
                "valid": False,
                "errors": ["No se pudo procesar la dirección. Por favor proporciona una dirección completa."]
            }
        
        # Check required fields
        required_fields = ["street", "exterior_number", "suburb", "municipality", "zipcode"]
        missing_fields = []
        
        for field in required_fields:
            if not parsed_address.get(field):
                field_names = {
                    "street": "calle",
                    "exterior_number": "número exterior", 
                    "suburb": "colonia",
                    "municipality": "municipio",
                    "zipcode": "código postal"
                }
                missing_fields.append(field_names.get(field, field))
        
        if missing_fields:
            return {
                "valid": False,
                "errors": [f"Faltan los siguientes datos de dirección: {', '.join(missing_fields)}"]
            }
        
        return {"valid": True, "errors": [], "parsed_address": parsed_address}
    
    def _parse_formatted_address(self, formatted_address: str) -> Optional[Dict[str, str]]:
        """Parse Google Maps formatted address into required components"""
        try:
            # Google Maps formatted address typically follows:
            # "Street Number, Neighborhood, Municipality, State Postal Code, Country"
            # e.g., "Av. Insurgentes Sur 1234, Del Valle, Benito Juárez, CDMX 03100, México"
            
            # Split by commas and clean whitespace
            parts = [part.strip() for part in formatted_address.split(',')]
            
            if len(parts) < 4:
                return None
            
            # Extract components
            street_and_number = parts[0]  # "Av. Insurgentes Sur 1234"
            suburb = parts[1]  # "Del Valle"
            municipality = parts[2]  # "Benito Juárez"
            
            # Find postal code in the last parts
            zipcode = None
            for part in reversed(parts):
                # Look for 5-digit postal code
                zipcode_match = re.search(r'\b(\d{5})\b', part)
                if zipcode_match:
                    zipcode = zipcode_match.group(1)
                    break
            
            # Extract street name and number
            # Look for number at the end of street_and_number
            number_match = re.search(r'(.+?)\s+(\d+[A-Za-z]*)$', street_and_number)
            if number_match:
                street = number_match.group(1).strip()
                exterior_number = number_match.group(2).strip()
            else:
                # Fallback: treat the whole thing as street
                street = street_and_number
                exterior_number = "S/N"
            
            if not zipcode:
                zipcode = "00000"  # Default fallback
            
            return {
                "street": street,
                "exterior_number": exterior_number,
                "interior_number": "",  # Not usually in formatted address
                "suburb": suburb,
                "municipality": municipality,
                "zipcode": zipcode,
                "email": ""  # Optional field
            }
            
        except Exception as e:
            logger.error(f"Error parsing formatted address '{formatted_address}': {e}")
            return None
    
    def _verify_and_calculate_prices(self, llm_order: Dict[str, Any], order_status: Dict[str, Any]) -> Dict[str, Any]:
        """Verify IDs and calculate prices"""
        final_items = []
        errors = []
        total_price = 0.0
        
        for item in llm_order.get('items', []):
            item_id = item.get('item_id')
            quantity = item.get('quantity', 1)
            
            menu_item = self.item_lookup.get(item_id)
            if not menu_item:
                errors.append(f"Artículo inválido: '{item_id}'")
                continue
            
            item_price = menu_item['price']
            line_total = item_price * quantity
            total_price += line_total
            
            final_item = item.copy()
            final_item['price'] = line_total
            final_item['item_name'] = menu_item['name']
            final_items.append(final_item)
        
        if errors:
            return {"valid": False, "errors": errors, "validated_order": {}}
        
        # Determine order_type code
        order_type_code = "2"  # Default pickup
        if order_status.get("order_type") == "delivery":
            order_type_code = "3"
        
        # Build customer object
        customer = {
            "name": order_status['user_name'],
            "phone": order_status['user_phone']
        }
        
        # Add delivery address fields if delivery order
        if order_type_code == "3" and order_status.get("parsed_delivery_address"):
            address = order_status["parsed_delivery_address"]
            customer.update({
                "street": address.get("street", ""),
                "exterior_number": address.get("exterior_number", ""),
                "interior_number": address.get("interior_number", ""),
                "suburb": address.get("suburb", ""),
                "municipality": address.get("municipality", ""),
                "zipcode": address.get("zipcode", ""),
                "email": address.get("email", "")
            })
            # Add shipping charge for delivery
            shipping_charge = 25.0
            total_price += shipping_charge
        
        final_order = {
            "order_id": f"TE-{datetime.now().strftime('%Y%m%d%H%M%S')}",
            "timestamp": datetime.now().isoformat(),
            "customer": customer,
            "items": final_items,
            "summary": {
                "subtotal": total_price - (25.0 if order_type_code == "3" else 0.0),
                "total": total_price,
                "items_count": sum(item['quantity'] for item in final_items)
            },
            "status": "pending",
            "order_type": order_type_code,
            "notes": ""
        }
        
        # Add shipping charge field for delivery orders
        if order_type_code == "3":
            final_order["shipping_charge"] = 25.0
        
        return {"valid": True, "errors": [], "validated_order": final_order}


async def send_order_to_todo_empanadas(
    validated_order: Dict[str, Any],
    call_state: Any  # Using Any to avoid circular imports
) -> Dict[str, Any]:
    """
    Sends a validated order to Todo Empanadas POS system.
    
    Args:
        validated_order: The order data validated by the agent
        call_state: The current conversation state
        
    Returns:
        Dict with success status, order_id, tracking_url, and error message if applicable
    """
    try:
        # If we need to use the Todo Empanadas validator
        if GROQ_API_KEY and not validated_order:
            # Load menu data
            from app.services.restaurant_manager import get_restaurant_manager
            restaurant_manager = get_restaurant_manager()
            menu_data = restaurant_manager.get_menu_data(call_state.phone_number_id)
            
            # Validate order using Todo Empanadas specific validator
            validator = TodoEmpanadasOrderValidator(menu_data, GROQ_API_KEY)
            validation_result = await validator.validate_order(call_state)
            
            if not validation_result['valid']:
                return {
                    "success": False,
                    "error": "; ".join(validation_result['errors'])
                }
            
            validated_order = validation_result['validated_order']
        
        # The validated_order is already in the correct format for Wansoft
        # Just ensure we have the order_id
        order_id = validated_order.get('order_id', f"TE-{str(uuid.uuid4())[:8].upper()}")
        
        # Log the order for debugging
        logger.info(f"Sending order {order_id} to Wansoft backend")
        logger.debug(f"Order payload: {json.dumps(validated_order, indent=2, ensure_ascii=False)}")
        
        # Send validated order to Wansoft backend
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                logger.info(f"🚀 Enviando orden {order_id} al backend de Wansoft...")
                logger.debug(f"Validated order payload: {json.dumps(validated_order, indent=2, ensure_ascii=False)}")
                
                response = await client.post(
                    WANSOFT_BACKEND_URL + "/crear-orden-wansoft/",
                    json=validated_order,
                    timeout=30.0
                )
                
                response.raise_for_status()
                
                logger.info(f"✅ Order {order_id} successfully sent to Wansoft backend")
                
                # Log the confirmed order locally as backup
                await _log_confirmed_order(validated_order)
                
                # Generate tracking URL
                tracking_url = f"https://todoempanadas.mx/tracking/{order_id}"
                
                return {
                    "success": True,
                    "order_id": order_id,
                    "tracking_url": tracking_url,
                    "estimated_time": "25-40 minutos"
                }
                
        except httpx.HTTPStatusError as e:
            logger.error(f"🚨 Wansoft backend HTTP error: {e.response.status_code} - {e.response.text}")
            return {
                "success": False,
                "error": f"Error del sistema: {e.response.status_code}",
                "details": str(e)
            }
        except Exception as e:
            logger.error(f"🚨 Error al enviar orden al backend de Wansoft: {e}")
            return {
                "success": False,
                "error": "Error al procesar la orden",
                "details": str(e)
            }
            
    except Exception as e:
        logger.error(f"Error sending order to Todo Empanadas: {str(e)}", exc_info=True)
        return {
            "success": False,
            "error": "Error técnico al procesar tu pedido",
            "details": str(e)
        }