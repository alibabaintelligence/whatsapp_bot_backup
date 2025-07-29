import json
import os
import asyncio
import logging
from dataclasses import dataclass, field
from typing import Iterable, List, Dict, Any, Optional, Tuple
from datetime import datetime
from pathlib import Path
import uuid

from rapidfuzz import process

from google import genai
from google.genai import types

from app.services.restaurant_manager import (
    get_restaurant_manager,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

@dataclass
class OrderItem:
    """
    Represents a fully specified item in the customer's order.
    This now includes all necessary fields for both simple and complex items.
    """

    unique_id: str
    name: str
    item_id: str
    quantity: int
    description: str
    final_price: float
    base_price: float
    modifier_ids: List[str] = field(default_factory=list)
    modifier_prices: Dict[str, float] = field(default_factory=dict)
    is_complete: bool = True
    missing_modifiers: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class CallState:
    """Maintains the current state of the customer conversation and order."""

    user_name: Optional[str] = None
    user_phone: Optional[str] = None
    phone_number_id: Optional[str] = None  # WhatsApp Business phone number ID
    restaurant_id: Optional[str] = None
    items: List[OrderItem] = field(default_factory=list)
    conversation_log: List[Dict[str, Any]] = field(default_factory=list)
    conversation_start_time: Optional[datetime] = None
    recent_tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    order_type: Optional[str] = None  # pickup, delivery, instore
    delivery_address: Optional[str] = None
    delivery_lat: Optional[float] = None
    delivery_lng: Optional[float] = None
    # Delivery calculation fields
    delivery_distance_km: Optional[float] = None
    delivery_fee: Optional[float] = None
    # delivery_time_minutes: Optional[int] = None
    formatted_address: Optional[str] = None
    # Payment tracking fields
    payment_link: Optional[str] = None
    payment_id: Optional[str] = None
    # payment_status: Optional[str] = None  # "pending", "paid", "failed"
    # payment_method: Optional[str] = "cash"  # "cash", "card"
    order_total: Optional[float] = None
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class OrderValidator:
    """
    Handles order validation using a hybrid approach:
    1. Groq's Llama model for Natural Language to ID mapping.
    2. Python-native logic for data verification and price calculation.
    """

    def __init__(
        self, menu_data: Dict[str, Any], gemini_client: genai.Client, model_name: str
    ):
        self.menu_data = menu_data
        self.gemini_client = gemini_client
        self.model_name = model_name
        self.item_lookup = {}
        for category in menu_data.get("categories", []):
            for item in category.get("items", []):
                self.item_lookup[item["id"]] = item

    async def validate_order(self, call_state: CallState) -> Dict[str, Any]:
        """
        Validates the order using a two-step process: LLM for mapping, Python for verification and calculation.
        """
        # STEP 1: Use LLM for NLU -> ID Mapping
        proposed_order_json = await self._get_proposed_order_from_llm(call_state)
        if not proposed_order_json:
            return {
                "valid": False,
                "errors": [
                    "El sistema no pudo interpretar la orden. Por favor, intente de nuevo."
                ],
                "validated_order": {},
            }

        # STEP 2: Use Python for rigorous verification and calculation
        return self._verify_and_calculate_order(proposed_order_json, call_state)

    async def _get_proposed_order_from_llm(
        self, call_state: CallState
    ) -> Optional[Dict[str, Any]]:
        """Calls LLM with a simplified prompt to only map natural language to IDs."""
        menu_str = self._format_menu_for_validation()
        order_str = self._format_order_for_validation(call_state)

        prompt = f"""Convierte un pedido de restaurante en lenguaje natural a formato JSON estructurado.

MENÚ DISPONIBLE:
{menu_str}

PEDIDO DEL CLIENTE:
{order_str}

TAREA: Convierte el pedido a JSON con IDs exactos del menú. NO calcules precios.

FORMATO REQUERIDO (solo JSON):
{{
  "items": [
    {{
      "item_id": "ID exacto del menú",
      "quantity": integer,
      "modifiers": ["lista de IDs de modificadores"]
    }}
  ]
}}

Responde ÚNICAMENTE con el objeto JSON.
"""
        try:
            print("[VALIDATION] 🕵️ Sending mapping prompt to Groq")
            # response = await self.groq_client.chat.completions.create(
            #     model="meta-llama/llama-4-maverick-17b-128e-instruct",
            #     messages=[{"role": "user", "content": prompt}],
            #     temperature=0.0,
            # )
            # result_text = response.choices[0].message.content.strip()
            # result_text = result_text.replace("```json", "").replace("```", "").strip()
            # return json.loads(result_text)
            response = await self.gemini_client.aio.models.generate_content(
                model=self.model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.0
                )
            )
            # The response text should be a valid JSON string
            result_text = response.text
            return json.loads(result_text)
        except Exception as e:
            print(f"[VALIDATION ERROR] 🕵️ LLM mapping failed: {e}")
            return None

    def _verify_and_calculate_order(
        self, proposed_order: Dict[str, Any], call_state: CallState
    ) -> Dict[str, Any]:
        """
        Verifies the LLM's proposed order against the menu and calculates prices,
        now including the cost of modifiers.
        """
        validated_items = []
        errors = []
        total_price = 0.0

        if "items" not in proposed_order or not isinstance(
            proposed_order["items"], list
        ):
            errors.append("El formato del pedido es inválido.")
            return {"valid": False, "errors": errors, "validated_order": {}}

        # Create a lookup for all possible modifiers by their ID
        all_modifiers_lookup = {
            mod["id"]: mod
            for group in self.menu_data.get("modifier_groups", [])
            for mod in group.get("items", [])
        }

        for item_proposal in proposed_order["items"]:
            item_id = item_proposal.get("item_id")
            quantity = item_proposal.get("quantity")

            if not item_id or item_id not in self.item_lookup:
                errors.append(
                    f"Artículo '{item_id or 'desconocido'}' no se encuentra en el menú."
                )
                continue
            if not isinstance(quantity, int) or quantity <= 0:
                errors.append(
                    f"La cantidad para '{item_id}' debe ser un número positivo."
                )
                continue

            # Start with the base price of the item
            menu_item_data = self.item_lookup[item_id]
            item_unit_price = menu_item_data["price"]
            print(f"[VALIDATOR] Base price for {item_id}: ${item_unit_price}")

            # Add the price of each selected modifier
            modifier_ids = item_proposal.get("modifiers", [])
            for mod_id in modifier_ids:
                modifier_data = all_modifiers_lookup.get(mod_id)
                if modifier_data:
                    modifier_price = modifier_data.get("price", 0)
                    item_unit_price += modifier_price
                    print(f"[VALIDATOR] Adding modifier {mod_id}: +${modifier_price} (total: ${item_unit_price})")
                else:
                    errors.append(
                        f"El modificador '{mod_id}' no es válido para '{item_id}'."
                    )

            if errors:
                continue  # Stop processing this item if errors were found

            final_item_price = item_unit_price * quantity
            total_price += final_item_price
            print(f"[VALIDATOR] Final item price: ${final_item_price} (unit: ${item_unit_price} x {quantity})")

            # Build modifier details with categories
            modifier_details = []
            modifiers_by_group = {}
            
            for mod_id in modifier_ids:
                # Find which group this modifier belongs to
                for group in self.menu_data.get("modifier_groups", []):
                    for mod_item in group.get("items", []):
                        if mod_item["id"] == mod_id:
                            group_name = group["name"]
                            if group_name not in modifiers_by_group:
                                modifiers_by_group[group_name] = []
                            modifiers_by_group[group_name].append(mod_item["name"])
                            modifier_details.append({
                                "id": mod_id,
                                "name": mod_item["name"],
                                "category": group_name
                            })
                            break
            
            # Build formatted description
            description_parts = []
            for group_name, items in modifiers_by_group.items():
                description_parts.append(f"{group_name}: {', '.join(items)}")
            
            validated_items.append(
                {
                    "item_id": item_id,
                    "quantity": quantity,
                    "item_name": menu_item_data["name"],
                    "modifiers": modifier_ids,
                    "modifier_details": modifier_details,
                    "formatted_description": " | ".join(description_parts),
                    "price": final_item_price,
                }
            )

        if errors:
            return {"valid": False, "errors": errors, "validated_order": {}}

        # (The rest of the function to build final_order remains the same)
        phone_number = (
            call_state.user_phone.replace(" ", "") if call_state.user_phone else None
        )
        final_order = {
            "customer_name": call_state.user_name,
            "customer_phone": phone_number,
            "items": validated_items,
            "total": total_price,
            "order_type": call_state.order_type,
            "restaurant_id": call_state.restaurant_id,
            "phone_number_id": call_state.phone_number_id,
        }
        if call_state.order_type == "delivery":
            final_order["delivery_address"] = call_state.delivery_address

        print(f"[VALIDATION SUCCESS] 🕵️ Verified order total: ${total_price}")
        print(f"[VALIDATION SUCCESS] 🕵️ Full order: {final_order}")
        return {"valid": True, "errors": [], "validated_order": final_order}

    def _format_menu_for_validation(self) -> str:
        """Format menu data for the validation prompt."""
        menu_str = ""
        for category in self.menu_data.get("categories", []):
            menu_str += f"{category['name']}:\n"
            for item in category.get("items", []):
                menu_str += f"  - {item['id']}: {item['name']} (${item['price']})\n"
            menu_str += "\n"
        return menu_str

    def _format_order_for_validation(self, call_state: CallState) -> str:
        """
        Formats the current order state for validation, now including the rich,
        structured data from the OrderItem objects, especially the IDs.
        """
        order_str = f"Nombre: {call_state.user_name or 'No proporcionado'}\n"
        order_str += f"Teléfono: {call_state.user_phone or 'No proporcionado'}\n"
        order_str += f"Tipo: {call_state.order_type or 'No especificado'}\n"
        order_str += "Artículos:\n"

        if not call_state.items:
            order_str += "  (Sin artículos)\n"
        else:
            for i, item in enumerate(call_state.items, 1):
                # Provide the LLM with the exact base item ID
                order_str += (
                    f"  {i}. {item.quantity}x {item.name} (item_id: {item.item_id})\n"
                )

                # Provide the human-readable description for context
                if item.description != "sin peticiones especiales":
                    order_str += f"     - Detalles: {item.description}\n"

                # CRITICAL: Provide the exact modifier IDs for validation
                if hasattr(item, "modifier_ids") and item.modifier_ids:
                    order_str += (
                        f"     - Modifier IDs: {', '.join(item.modifier_ids)}\n"
                    )

        return order_str


def fuzzy_match_menu_item(
    spoken: str, menu_data: Dict[str, Any]
) -> Optional[Tuple[str, str, float]]:
    """
    Find the best fuzzy match for a spoken item name in the menu.
    Returns: Tuple of (item_id, item_name, price) if found, None otherwise
    """
    all_items = []
    for category in menu_data.get("categories", []):
        for item in category.get("items", []):
            all_items.append((item["name"], item["id"], item["price"]))

    if not all_items:
        return None

    item_names = [item[0].lower() for item in all_items]
    result = process.extractOne(spoken.lower(), item_names, score_cutoff=70)

    if result:
        matched_name, confidence_score, index = result
        for item_name, item_id, price in all_items:
            if item_name.lower() == matched_name:
                return (item_id, item_name, price)

    return None


def find_best_match(description: str, items: List[OrderItem]) -> Optional[OrderItem]:
    """
    Find the best matching OrderItem based on natural language description.
    """
    if not items:
        return None

    # First try to match just against item names
    item_names = [item.name for item in items]
    result = process.extractOne(
        description.lower(), [name.lower() for name in item_names], score_cutoff=60
    )

    if result:
        matched_name, confidence_score, index = result
        return items[index]

    # If no good match on names, try with full descriptions
    descriptions = [f"{item.name} {item.description}" for item in items]
    result = process.extractOne(description.lower(), descriptions, score_cutoff=50)

    if result:
        matched_desc, confidence_score, index = result
        return items[index]

    return None


def suggest_similar_items(spoken: str, menu_data: Dict[str, Any]) -> List[str]:
    """Suggest similar menu items if an exact match isn't found."""
    all_items = []
    for category in menu_data.get("categories", []):
        for item in category.get("items", []):
            all_items.append(item["name"])

    results = process.extract(spoken.lower(), all_items, limit=3, score_cutoff=40)
    return [result[0] for result in results]


class WhatsAppAgent:
    """
    WhatsApp restaurant agent with dynamic instruction building for multiple restaurants.
    Preserves the intelligent patterns from the voice agent with multi-restaurant support.
    """

    def __init__(
        self,
        phone_number_id: str,
        call_state: CallState,
        gemini_client: genai.Client,
        model_name: str = "gemini-2.5-flash",
        # groq_client: AsyncGroq
    ):
        """Initialize the WhatsApp agent with restaurant-specific configuration."""
        self.phone_number_id = phone_number_id
        self.call_state = call_state
        self.call_state.phone_number_id = phone_number_id
        # self.groq_client = groq_client+
        self.gemini_client = gemini_client
        self.model_name = model_name

        # Get restaurant manager and configuration
        self.restaurant_manager = get_restaurant_manager()
        self.restaurant_config = self.restaurant_manager.get_restaurant_by_phone_id(
            phone_number_id
        )

        if not self.restaurant_config:
            raise ValueError(
                f"No restaurant configuration found for phone number ID: {phone_number_id}"
            )

        self.call_state.restaurant_id = self.restaurant_config["id"]
        self.menu_data = self.restaurant_config["menu_data"]
        self.validator = OrderValidator(self.menu_data, self.gemini_client, self.model_name)

        print(f"WhatsApp Agent initialized for {self.restaurant_config['name']}")

    def _build_instructions(self) -> str:
        """
        Builds dynamic system prompt, optimized for WhatsApp text conversation.
        This is the key pattern from the voice agent - instructions are rebuilt on every state change.
        """
        if self.restaurant_config is None:
            return "Error: Restaurante no configurado. (whatsapp_agent_v3.py _build_instructions)"

        restaurant_name = self.restaurant_config["name"]
        brand_voice = self.restaurant_config.get(
            "brand_voice", "Profesional y amigable"
        )
        supported_order_types = self.restaurant_config.get(
            "supported_order_types", ["pickup"]
        )

        # Section 1: Persona and Context
        instructions = f"""Eres el WhatsApp de "{restaurant_name}".

PERSONALIDAD: {brand_voice}
Respuestas breves y concisas. Usa emojis con moderación.

TIPOS DE PEDIDO SOPORTADOS: {', '.join(supported_order_types)}
NOTA: Por el momento, solo aceptamos pago en efectivo en la entrega.
"""

        # Menu overview with item names and prominent IDs
        menu_str = "MENÚ:\n"
        for category in self.menu_data.get("categories", []):
            menu_str += f"\n**{category['name']}**:\n"
            items = category.get("items", [])
            if len(items) <= 8:  # Show all items if 8 or fewer
                for item in items:
                    menu_str += f"- {item['name']} → ID:`{item['id']}` - ${item['price']}\n"
            else:  # Compact display for larger categories
                # Show first 6 items
                for item in items:
                # for item in items[:6]:
                    menu_str += f"- {item['name']} → ID:`{item['id']}` - ${item['price']}\n"
                # menu_str += f"- ...y {len(items) - 6} opciones más\n"

        # Section 3: Current Order State
        order_str = "\nORDEN ACTUAL:\n"
        if not self.call_state.items:
            order_str += "Vacía\n"
        else:
            total_order = 0
            for item in self.call_state.items:
                item_total = item.final_price * item.quantity
                total_order += item_total
                
                # Show base item with price
                order_str += f"- {item.quantity}x {item.name} - ${item.base_price}"
                
                # Show modifier IDs grouped by category with modifiability indicators
                if item.modifier_ids:
                    # Group modifiers by their categories
                    modifiers_by_group = {}
                    modifiable_groups = self._get_modifiable_groups(item)
                    modifiable_group_ids = {group["id"] for group in modifiable_groups}
                    
                    for mod_id in item.modifier_ids:
                        # Find which group this modifier belongs to
                        for group in self.menu_data.get("modifier_groups", []):
                            for mod_item in group.get("items", []):
                                if mod_item["id"] == mod_id:
                                    group_name = group["name"]
                                    group_id = group["id"]
                                    
                                    if group_name not in modifiers_by_group:
                                        modifiers_by_group[group_name] = {
                                            "modifiers": [],
                                            "is_modifiable": group_id in modifiable_group_ids
                                        }
                                    
                                    mod_price = item.modifier_prices.get(mod_id, 0)
                                    price_part = f" +${mod_price}" if mod_price > 0 else ""
                                    modifiers_by_group[group_name]["modifiers"].append(f"ID:`{mod_id}`{price_part}")
                                    break
                    
                    # Format grouped modifiers
                    group_parts = []
                    for group_name, group_info in modifiers_by_group.items():
                        modifier_list = ", ".join(group_info["modifiers"])
                        edit_indicator = " ✏️" if group_info["is_modifiable"] else ""
                        group_parts.append(f"{group_name}: {modifier_list}{edit_indicator}")
                    
                    order_str += f"\n  Mods: {' | '.join(group_parts)}"
                
                # Show item total
                order_str += f"\n  Subtotal: ${item_total:.2f}"

                if not item.is_complete:
                    pending_modifiers = self._format_pending_modifiers(item)
                    order_str += f"\n  📍 ITEM_ID: `{item.item_id}`\n  ⏳ PENDIENTE (completa con add_modifier_to_item): {pending_modifiers}"
                
                order_str += "\n"
            
            if self.call_state.items:
                order_str += f"\n💰 TOTAL: ${total_order:.2f}\n"

        # Section 4: Customer Info and Order Type
        customer_str = f"CLIENTE:\n"
        customer_str += f"Nombre: {self.call_state.user_name or 'Pendiente'}\n"
        customer_str += f"Teléfono: {self.call_state.user_phone or 'Pendiente'}\n"
        customer_str += (
            f"Tipo pedido: {self.call_state.order_type or 'No especificado'}\n"
        )
        customer_str += f"Método de pago: Efectivo\n"

        if self.call_state.order_type == "delivery":
            if self.call_state.delivery_address:
                customer_str += f"Dirección: {self.call_state.delivery_address}\n"
                if self.call_state.delivery_distance_km:
                    customer_str += (
                        f"Distancia: {self.call_state.delivery_distance_km} km\n"
                    )
                if self.call_state.delivery_fee:
                    customer_str += f"Costo de envío: ${self.call_state.delivery_fee}\n"

        # Section 5: Recent Tool Calls (provides conversation continuity)
        tool_history_str = "\nACCIONES RECIENTES:\n"
        if self.call_state.recent_tool_calls:
            for call in self.call_state.recent_tool_calls[-5:]:  # Last 5 actions
                tool_history_str += f"- {call['tool']}: {call['result']}\n"
        else:
            tool_history_str += "Ninguna\n"

        # # Section: Payment Status
        # payment_str = "\nESTADO DE PAGO:\n"
        # if self.call_state.payment_link:
        #     payment_str += f"Enlace de pago: {self.call_state.payment_link}\n"
        #     payment_str += f"Estado: {self.call_state.payment_status or 'pendiente'}\n"
        #     payment_str += f"Total: ${self.call_state.order_total or 0:.2f}\n"
        # else:
        #     payment_str += "Sin pago pendiente\n"

        guidelines = f"""
REGLAS IMPORTANTES:
• SIEMPRE usa IDs exactos (los que están entre `backticks`)
• Para items: usa ITEM_ID del menú (ej: `pizza_planetaria`)
• Para modificadores: usa MODIFIER_IDs de PENDIENTE (ej: `pepperoni`, `orilla_mozarella`)

FLUJO:
1. Si hay PENDIENTE → completa con `add_modifier_to_item(item_id, modifier_ids)`
2. Cliente pide nuevo item → `add_item_to_order(item_id)`
3. Cliente quiere cambiar → `remove_modifier_from_item(item_id, modifier_ids)` o `add_modifier_to_item(item_id, modifier_ids)`

UBICACIONES:
"""
        locations = self.restaurant_manager.get_locations(self.phone_number_id)
        for location in locations:
            guidelines += f"- {location['name']}: {location['address']}\n"

        # Combine all sections
        full_prompt = (
            instructions
            + menu_str
            + order_str
            + customer_str
            + tool_history_str
            + guidelines
        )
        return full_prompt

    def _format_pending_modifiers(self, item) -> str:
        """Format pending modifiers with their available options inline."""
        modifier_groups_map = {
            mg["id"]: mg for mg in self.menu_data.get("modifier_groups", [])
        }
        
        formatted_groups = []
        for group_info in item.missing_modifiers:
            group_id = group_info["id"]
            group = modifier_groups_map.get(group_id)
            if group:
                group_name = group["name"]
                # Format options for this specific group
                options = []
                for option in group.get("items", []):
                    price_str = f" +${option['price']}" if option.get("price", 0) > 0 else ""
                    options.append(f"ID:`{option['id']}` ({option['name']}{price_str})")
                
                # Limit options display to avoid too much text
                if len(options) > 5:
                    display_options = options[:4] + [f"...+{len(options)-4} más"]
                else:
                    display_options = options
                
                # Add requirement info
                req_info = ""
                if group.get("required"):
                    min_select = group.get("min_select", 1)
                    max_select = group.get("max_select", 1)
                    if min_select == max_select:
                        req_info = f" (elige {min_select})"
                    else:
                        req_info = f" (elige {min_select}-{max_select})"
                else:
                    req_info = " (opcional)"
                
                formatted_groups.append(f"\n    • {group_name}{req_info}: {', '.join(display_options)}")
        
        return "; ".join(formatted_groups)

    def _get_modifiable_groups(self, item) -> List[Dict[str, Any]]:
        """Get modifier groups that can still be modified (haven't reached max capacity)."""
        # Get all possible modifier groups for this item
        item_category = None
        for category in self.menu_data.get("categories", []):
            for menu_item in category.get("items", []):
                if menu_item["id"] == item.item_id:
                    item_category = category
                    break
            if item_category:
                break
        
        if not item_category:
            return []
            
        # Get modifier groups for this item
        item_modifier_groups = item_category.get("default_modifier_groups", [])
        modifier_groups_map = {
            mg["id"]: mg for mg in self.menu_data.get("modifier_groups", [])
        }
        
        # Count current selections per group
        group_selections = {}
        for mod_id in item.modifier_ids:
            for group in self.menu_data.get("modifier_groups", []):
                for mod_item in group.get("items", []):
                    if mod_item["id"] == mod_id:
                        group_id = group["id"]
                        group_selections[group_id] = group_selections.get(group_id, 0) + 1
                        break
        
        # Get groups that can still be modified
        modifiable_groups = []
        for group_id in item_modifier_groups:
            group_data = modifier_groups_map.get(group_id)
            if group_data:
                current_selections = group_selections.get(group_id, 0)
                max_allowed = group_data.get("max_select", 1)
                
                # Group is modifiable if under max capacity
                if current_selections < max_allowed:
                    modifiable_groups.append(group_data)
        
        return modifiable_groups

    def _format_item_with_categories(self, item) -> str:
        """Format item description with modifier categories for POS."""
        if not item.modifier_ids:
            return ""
        
        # Get modifier groups map
        modifier_groups_map = {
            mg["id"]: mg for mg in self.menu_data.get("modifier_groups", [])
        }
        
        # Map modifiers to their groups
        modifiers_by_group = {}
        for mod_id in item.modifier_ids:
            # Find which group this modifier belongs to
            for group in self.menu_data.get("modifier_groups", []):
                for mod_item in group.get("items", []):
                    if mod_item["id"] == mod_id:
                        group_name = group["name"]
                        if group_name not in modifiers_by_group:
                            modifiers_by_group[group_name] = []
                        modifiers_by_group[group_name].append(mod_item["name"])
                        break
        
        # Format the description
        parts = []
        # Define order for consistency
        group_order = ["Ingredientes", "Orilla", "Aderezos", "Ingredientes Extra", "Aderezos Extra"]
        
        for group_name in group_order:
            if group_name in modifiers_by_group:
                items_str = ", ".join(modifiers_by_group[group_name])
                parts.append(f"{group_name}: {items_str}")
        
        # Add any remaining groups not in the standard order
        for group_name, items in modifiers_by_group.items():
            if group_name not in group_order:
                items_str = ", ".join(items)
                parts.append(f"{group_name}: {items_str}")
        
        return " | ".join(parts)

    def _record_tool_call(self, tool_name: str, result: str):
        """Record a tool call and its result for instruction context."""
        tool_call = {
            "tool": tool_name,
            "result": result,
            "timestamp": datetime.now().isoformat(),
        }
        self.call_state.recent_tool_calls.append(tool_call)
        # Keep only the last 5 tool calls to prevent prompt bloat
        if len(self.call_state.recent_tool_calls) > 5:
            self.call_state.recent_tool_calls.pop(0)

    def _serialize_call_state_for_logging(self) -> Dict[str, Any]:
        """Helper to create a clean, serializable dictionary of the call state for logging."""
        return {
            "user_name": self.call_state.user_name,
            "user_phone": self.call_state.user_phone,
            "restaurant_id": self.call_state.restaurant_id,
            "items": [item.__dict__ for item in self.call_state.items],
            "order_type": self.call_state.order_type,
            "delivery_address": self.call_state.delivery_address,
            "delivery_fee": self.call_state.delivery_fee,
            # "payment_status": self.call_state.payment_status,
            "order_total": self.call_state.order_total,
            "conversation_log_count": len(self.call_state.conversation_log),
            "recent_tool_calls_count": len(self.call_state.recent_tool_calls),
        }

    async def add_item_to_order(self, item_id: str, quantity: int = 1) -> str:
        """
        Adds an item to the order. If the item has required modifiers, it's
        added as incomplete. Otherwise, it's added as complete.
        """
        print(f"[TOOL] add_item_to_order: item_id='{item_id}', quantity={quantity}")
        async with self.call_state._lock:
            base_item = self.validator.item_lookup.get(item_id)
            if not base_item:
                # Try fuzzy matching to suggest similar items
                from rapidfuzz import process
                all_item_ids = list(self.validator.item_lookup.keys())
                result = process.extractOne(item_id, all_item_ids, score_cutoff=60)
                
                if result:
                    suggested_id, score, _ = result
                    suggested_name = self.validator.item_lookup[suggested_id]["name"]
                    return f"Error: No encontré el producto con ID '{item_id}'. ¿Quisiste decir '{suggested_id}' ({suggested_name})?"
                else:
                    return f"Error: No se pudo encontrar el producto con ID '{item_id}'."

            # Find the category of the item to check for default modifiers
            item_category = None
            for category in self.menu_data.get("categories", []):
                for item in category.get("items", []):
                    if item["id"] == item_id:
                        item_category = category
                        break
                if item_category:
                    break

            # Determine required modifiers for this item
            required_modifiers = []
            modifier_groups_map = {
                mg["id"]: mg for mg in self.menu_data.get("modifier_groups", [])
            }

            # Check both item-specific and category-default modifier groups
            item_modifier_groups = base_item.get("default_modifier_groups", [])
            if not item_modifier_groups and item_category:
                item_modifier_groups = item_category.get("default_modifier_groups", [])

            for group_id in item_modifier_groups:
                group = modifier_groups_map.get(group_id)
                if group and group.get("required"):
                    required_modifiers.append(group)

            # Create the OrderItem
            new_item = OrderItem(
                unique_id=f"item_{uuid.uuid4().hex[:6]}",
                name=base_item["name"],
                item_id=item_id,
                quantity=quantity,
                description="",  # Will be built from modifiers
                final_price=base_item["price"],
                base_price=base_item["price"],
                modifier_ids=[],
                modifier_prices={},
                is_complete=not bool(required_modifiers),
                missing_modifiers=required_modifiers,
            )

            self.call_state.items.append(new_item)

            if new_item.is_complete:
                result = f"Agregué {quantity}x {base_item['name']} a tu orden."
                self._record_tool_call("add_item_to_order", result)
                return result
            else:
                missing_list = ", ".join(
                    [group["name"] for group in required_modifiers]
                )
                result = (
                    f"Agregué {quantity}x {base_item['name']} a tu orden. Para continuar, necesito que elijas: {missing_list}. "
                    f"Empecemos con ¿qué {required_modifiers[0]['name'].lower()} te gustaría?"
                )
                self._record_tool_call("add_item_to_order", result)
                return result

    async def add_modifier_to_item(
        self, item_id: str, modifier_ids: list = None, modifier_id: str = None
    ) -> str:
        """
        Adds one or more modifiers to an incomplete item in the order.
        """
        # Handle both single modifier (backward compatibility) and multiple modifiers
        if modifier_id:
            modifier_ids = [modifier_id]
        elif not modifier_ids:
            return "Error: Debes proporcionar al menos un modificador."
            
        print(
            f"[TOOL] add_modifier_to_item: item_id='{item_id}', modifier_ids={modifier_ids}"
        )
        async with self.call_state._lock:
            # Find the incomplete item by item_id
            target_item = None
            for item in self.call_state.items:
                if (
                    not item.is_complete
                    and item.item_id == item_id
                ):
                    target_item = item
                    break

            if not target_item:
                return f"Error: No encontré un artículo incompleto con ID '{item_id}' en tu orden para agregarle la opción."

            # Find modifier data map
            all_modifiers_map = {
                mod["id"]: mod
                for group in self.menu_data.get("modifier_groups", [])
                for mod in group.get("items", [])
            }
            
            # Process each modifier
            added_modifiers = []
            total_added_price = 0
            
            for modifier_id in modifier_ids:
                modifier_data = all_modifiers_map.get(modifier_id)
                if not modifier_data:
                    # Try context-aware fuzzy matching within current pending modifier groups
                    from rapidfuzz import process
                    
                    # Get modifiers only from current pending groups
                    pending_group_modifiers = {}
                    for pending_group in target_item.missing_modifiers:
                        group_id = pending_group["id"]
                        for group in self.menu_data.get("modifier_groups", []):
                            if group["id"] == group_id:
                                for mod_item in group.get("items", []):
                                    pending_group_modifiers[mod_item["id"]] = {
                                        "name": mod_item["name"],
                                        "group": group["name"]
                                    }
                                break
                    
                    if pending_group_modifiers:
                        # Try fuzzy matching only within pending groups
                        pending_modifier_ids = list(pending_group_modifiers.keys())
                        result = process.extractOne(modifier_id, pending_modifier_ids, score_cutoff=60)
                        
                        if result:
                            suggested_id, _, _ = result
                            suggested_info = pending_group_modifiers[suggested_id]
                            return f"Error: El modificador '{modifier_id}' no existe. ¿Quisiste decir '{suggested_id}' ({suggested_info['name']}) de {suggested_info['group']}?"
                    
                    return f"Error: El modificador '{modifier_id}' no existe en las opciones pendientes."
                
                # Add valid modifier
                target_item.modifier_ids.append(modifier_id)
                modifier_price = modifier_data.get("price", 0)
                target_item.final_price += modifier_price
                target_item.modifier_prices[modifier_id] = modifier_price
                added_modifiers.append(modifier_data["name"])
                total_added_price += modifier_price

            # Update description
            current_mods = [
                all_modifiers_map[mod_id]["name"] for mod_id in target_item.modifier_ids
            ]
            target_item.description = ", ".join(current_mods)

            # Check if the item is now complete
            modifier_groups_map = {
                mg["id"]: mg for mg in self.menu_data.get("modifier_groups", [])
            }
            
            # Count selections per group
            group_selections = {}
            for mod_id in target_item.modifier_ids:
                for group in self.menu_data.get("modifier_groups", []):
                    for mod_item in group.get("items", []):
                        if mod_item["id"] == mod_id:
                            group_id = group["id"]
                            group_selections[group_id] = group_selections.get(group_id, 0) + 1
                            break

            # Keep only groups that haven't met minimum requirements
            still_missing = []
            for group in target_item.missing_modifiers:
                group_id = group["id"]
                group_data = modifier_groups_map.get(group_id)
                if group_data:
                    current_selections = group_selections.get(group_id, 0)
                    min_required = group_data.get("min_select", 1)
                    
                    # Keep group only if under min requirement
                    if current_selections < min_required:
                        still_missing.append(group)
            
            target_item.missing_modifiers = still_missing

            if not still_missing:
                target_item.is_complete = True
                modifier_list = ", ".join(added_modifiers)
                result = f"¡Listo! Terminé de configurar tu {target_item.name} con {target_item.description}."
                self._record_tool_call("add_modifier_to_item", result)
                return result
            else:
                modifier_list = ", ".join(added_modifiers)
                result = f"OK, agregué {modifier_list}."
                self._record_tool_call("add_modifier_to_item", result)
                return result

    async def remove_modifier_from_item(self, item_id: str, modifier_ids: list) -> str:
        """Remove modifiers from an item in the order."""
        print(f"[TOOL] remove_modifier_from_item: item_id='{item_id}', modifier_ids={modifier_ids}")
        
        async with self.call_state._lock:
            # Find the item by item_id
            target_item = None
            for item in self.call_state.items:
                if item.item_id == item_id:
                    target_item = item
                    break

            if not target_item:
                return f"Error: No encontré un artículo con ID '{item_id}' en tu orden."

            # Find modifier data
            all_modifiers_map = {
                mod["id"]: mod
                for group in self.menu_data.get("modifier_groups", [])
                for mod in group.get("items", [])
            }
            
            removed_modifiers = []
            total_removed_price = 0
            
            for modifier_id in modifier_ids:
                if modifier_id in target_item.modifier_ids:
                    # Remove modifier
                    target_item.modifier_ids.remove(modifier_id)
                    modifier_price = target_item.modifier_prices.get(modifier_id, 0)
                    target_item.final_price -= modifier_price
                    del target_item.modifier_prices[modifier_id]
                    
                    modifier_data = all_modifiers_map.get(modifier_id)
                    if modifier_data:
                        removed_modifiers.append(modifier_data["name"])
                        total_removed_price += modifier_price

            if removed_modifiers:
                # Update description
                current_mods = [
                    all_modifiers_map[mod_id]["name"] for mod_id in target_item.modifier_ids
                ]
                target_item.description = ", ".join(current_mods) if current_mods else ""
                
                # Re-evaluate missing modifiers (this will add groups back if under minimum)
                self._update_missing_modifiers(target_item)
                
                modifier_list = ", ".join(removed_modifiers)
                result = f"OK, quité {modifier_list}."
                self._record_tool_call("remove_modifier_from_item", result)
                return result
            else:
                return f"No encontré los modificadores especificados en {target_item.name}."

    def _update_missing_modifiers(self, target_item):
        """Re-evaluate which modifier groups should be shown as pending for an item."""
        # Get all possible modifier groups for this item
        item_category = None
        for category in self.menu_data.get("categories", []):
            for item in category.get("items", []):
                if item["id"] == target_item.item_id:
                    item_category = category
                    break
            if item_category:
                break
        
        if not item_category:
            return
            
        # Get modifier groups for this item
        item_modifier_groups = item_category.get("default_modifier_groups", [])
        modifier_groups_map = {
            mg["id"]: mg for mg in self.menu_data.get("modifier_groups", [])
        }
        
        # Count current selections per group
        group_selections = {}
        for mod_id in target_item.modifier_ids:
            for group in self.menu_data.get("modifier_groups", []):
                for mod_item in group.get("items", []):
                    if mod_item["id"] == mod_id:
                        group_id = group["id"]
                        group_selections[group_id] = group_selections.get(group_id, 0) + 1
                        break
        
        # Build missing modifiers list
        missing_modifiers = []
        for group_id in item_modifier_groups:
            group_data = modifier_groups_map.get(group_id)
            if group_data:
                current_selections = group_selections.get(group_id, 0)
                min_required = group_data.get("min_select", 1)
                max_allowed = group_data.get("max_select", 1)
                
                # Add group if under min requirement OR under max capacity
                if current_selections < min_required or current_selections < max_allowed:
                    missing_modifiers.append(group_data)
        
        target_item.missing_modifiers = missing_modifiers
        target_item.is_complete = not any(
            group_selections.get(group["id"], 0) < group.get("min_select", 1)
            for group in missing_modifiers
            if group.get("required", False)
        )

    async def modify_order(self, item_description: str, change: str) -> str:
        """Modify an existing item in the order."""
        print(
            f"[TOOL] modify_order: item_description='{item_description}', change='{change}'"
        )

        async with self.call_state._lock:
            target_item = find_best_match(item_description, self.call_state.items)

            if not target_item:
                if self.call_state.items:
                    items_list = ", ".join(
                        [
                            f"{item.quantity}x {item.name}"
                            for item in self.call_state.items
                        ]
                    )
                    return f"¿Cuál de estos quieres cambiar? Tienes: {items_list}"
                else:
                    return "Todavía no has pedido nada. ¿Qué te gustaría ordenar?"

            # Apply modification
            original_description = target_item.description
            if "quitar" in change.lower() or "sin" in change.lower():
                # Simple removal logic
                desc_parts = [
                    part.strip() for part in target_item.description.split(",")
                ]
                removal_words = change.lower().split()
                filtered_parts = []
                for part in desc_parts:
                    if not any(word in part.lower() for word in removal_words):
                        filtered_parts.append(part)
                target_item.description = (
                    ", ".join(filtered_parts)
                    if filtered_parts
                    else "sin peticiones especiales"
                )
            else:
                # Add to description
                if target_item.description == "sin peticiones especiales":
                    target_item.description = change
                else:
                    target_item.description += f", {change}"

            result = f"Modifiqué {target_item.name}: {target_item.description}"
            self._record_tool_call("modify_order", result)
            return result

    async def get_item_details(self, item_id: str) -> str:
        """Get detailed information about a specific menu item."""
        print(f"[TOOL] get_item_details: item_id='{item_id}'")
        
        # Find the item in the menu
        for category in self.menu_data.get("categories", []):
            for item in category.get("items", []):
                if item["id"] == item_id:
                    # Build detailed response
                    details = f"**{item['name']}** - ${item['price']}\n"
                    details += f"{item['description']}\n"
                    
                    # Add modifier group info if available
                    modifier_groups = item.get("default_modifier_groups", 
                                             category.get("default_modifier_groups", []))
                    if modifier_groups:
                        details += "\nOpciones disponibles:"
                        modifier_map = {mg["id"]: mg for mg in self.menu_data.get("modifier_groups", [])}
                        for group_id in modifier_groups:
                            if group := modifier_map.get(group_id):
                                req = "Obligatorio" if group.get("required") else "Opcional"
                                details += f"\n- {group['name']} ({req})"
                    
                    return details
        
        return f"No encontré información sobre el item '{item_id}'."

    async def get_available_modifiers(self, item_id: str = None, group_id: str = None) -> str:
        """Get available modifiers for any item or specific modifier group - for user questions."""
        print(f"[TOOL] get_available_modifiers: item_id='{item_id}', group_id='{group_id}'")
        
        modifier_groups_map = {
            mg["id"]: mg for mg in self.menu_data.get("modifier_groups", [])
        }
        
        # If specific group is requested
        if group_id:
            group = modifier_groups_map.get(group_id)
            if not group:
                return f"No encontré el grupo de modificadores '{group_id}'."
            
            options = []
            for option in group.get("items", []):
                price_str = f" +${option['price']}" if option.get("price", 0) > 0 else ""
                options.append(f"• **{option['name']}**{price_str}")
            
            req_info = ""
            if group.get("required"):
                min_select = group.get("min_select", 1)
                max_select = group.get("max_select", 1)
                if min_select == max_select:
                    req_info = f" (elige {min_select})"
                else:
                    req_info = f" (elige {min_select}-{max_select})"
            else:
                req_info = " (opcional)"
            
            return f"**{group['name']}{req_info}:**\n" + "\n".join(options)
        
        # If specific item is requested, show its modifier groups
        if item_id:
            # Find the item and its category
            item_category = None
            menu_item = None
            for category in self.menu_data.get("categories", []):
                for item in category.get("items", []):
                    if item["id"] == item_id:
                        item_category = category
                        menu_item = item
                        break
                if item_category:
                    break
            
            if not menu_item:
                return f"No encontré el item '{item_id}' en el menú."
            
            # Get modifier groups for this item
            item_modifier_groups = menu_item.get("default_modifier_groups", [])
            if not item_modifier_groups and item_category:
                item_modifier_groups = item_category.get("default_modifier_groups", [])
            
            if not item_modifier_groups:
                return f"El item **{menu_item['name']}** no tiene opciones de modificadores."
            
            response = f"Opciones disponibles para **{menu_item['name']}**:\n\n"
            for group_id in item_modifier_groups:
                group = modifier_groups_map.get(group_id)
                if group:
                    options = []
                    for option in group.get("items", []):
                        price_str = f" +${option['price']}" if option.get("price", 0) > 0 else ""
                        options.append(f"  • {option['name']}{price_str}")
                    
                    req_info = ""
                    if group.get("required"):
                        min_select = group.get("min_select", 1)
                        max_select = group.get("max_select", 1)
                        if min_select == max_select:
                            req_info = f" (elige {min_select})"
                        else:
                            req_info = f" (elige {min_select}-{max_select})"
                    else:
                        req_info = " (opcional)"
                    
                    response += f"**{group['name']}{req_info}:**\n" + "\n".join(options) + "\n\n"
            
            return response.strip()
        
        # If no specific item or group, show general modifier groups available
        response = "Grupos de modificadores disponibles:\n\n"
        for group_id, group in modifier_groups_map.items():
            response += f"**{group['name']}**: "
            sample_options = [opt["name"] for opt in group.get("items", [])[:3]]
            if len(group.get("items", [])) > 3:
                sample_options.append(f"...y {len(group.get('items', [])) - 3} más")
            response += ", ".join(sample_options) + "\n"
        
        return response

    async def remove_item_from_order(self, item_description: str, quantity: int = 1) -> str:
        """Remove items from the order."""
        print(
            f"[TOOL] remove_item_from_order: item_description='{item_description}', quantity={quantity}"
        )

        async with self.call_state._lock:
            target_item = find_best_match(item_description, self.call_state.items)

            if not target_item:
                return "No encuentro ese producto en tu pedido. ¿Qué querías quitar?"

            if target_item.quantity <= quantity:
                # Remove completely
                self.call_state.items.remove(target_item)
                result = f"Eliminé {target_item.name} del pedido"
                self._record_tool_call("remove_item_from_order", result)
                return result
            else:
                # Reduce quantity
                target_item.quantity -= quantity
                result = (
                    f"Reduje cantidad de {target_item.name} a {target_item.quantity}"
                )
                self._record_tool_call("remove_item_from_order", result)
                return result

    async def update_customer_info(
        self,
        name: Optional[str] = None,
        phone: Optional[str] = None,
        order_type: Optional[str] = None,
        delivery_address: Optional[str] = None,
    ) -> str:
        """Saves customer info and uses detailed validation to provide
        specific feedback on addresses."""
        print(
            f"[TOOL] update_customer_info: name='{name}', phone='{phone}', type='{order_type}', address='{delivery_address}'"
        )

        async with self.call_state._lock:
            info_parts = []
            if name:
                self.call_state.user_name = name
                info_parts.append(f"nombre: {name}")
            if phone:
                self.call_state.user_phone = phone
                info_parts.append(f"teléfono: {phone}")
            if order_type:
                self.call_state.order_type = order_type
                info_parts.append(f"tipo: {order_type}")

            if delivery_address and self.call_state.order_type == "delivery":
                from app.services.maps_service import get_maps_service

                maps_service = get_maps_service()

                validation_result = await maps_service.validate_address(
                    delivery_address
                )

                if validation_result.get("success"):
                    delivery_calc = await maps_service.calculate_delivery(
                        validation_result["lat"], validation_result["lng"]
                    )

                    if delivery_calc and delivery_calc.is_within_zone:
                        # Save the Google Maps formatted address as the delivery address
                        self.call_state.delivery_address = validation_result[
                            "formatted_address"
                        ]
                        self.call_state.delivery_lat = validation_result["lat"]
                        self.call_state.delivery_lng = validation_result["lng"]
                        self.call_state.formatted_address = validation_result[
                            "formatted_address"
                        ]
                        self.call_state.delivery_distance_km = delivery_calc.distance_km
                        self.call_state.delivery_fee = delivery_calc.delivery_fee
                        # self.call_state.delivery_time_minutes = (
                        #     delivery_calc.estimated_time
                        # )

                        result = (
                            f"¡Perfecto! He confirmado tu dirección:\n📍 {validation_result['formatted_address']}\n\n"
                            f"📏 Distancia: {delivery_calc.distance_km} km\n"
                            f"🚚 Costo de envío: ${delivery_calc.delivery_fee:.2f}\n"
                        )
                        self._record_tool_call(
                            "update_customer_info",
                            f"Dirección geocodificada: {validation_result['formatted_address']}",
                        )
                        return result
                    elif delivery_calc:
                        return f"Lo siento, tu dirección está fuera de nuestra zona de entrega. La distancia es {delivery_calc.distance_km} km."
                    else:
                        return "Pude validar tu dirección, pero no pude calcular la distancia de envío. Intenta de nuevo."
                else:
                    # Address validation failed. Provide a specific, helpful reason to the user.
                    reason = validation_result.get("reason")
                    if reason == "NOT_A_SPECIFIC_BUILDING":
                        suggestion = validation_result.get("suggestion")
                        response = f"No pude encontrar un edificio o casa específica para la dirección '{delivery_address}'. "
                        if suggestion:
                            response += f"Google Maps sugiere que podría ser '{suggestion}'. ¿Puedes confirmar o proporcionar más detalles como un número de apartamento o una referencia?"
                        else:
                            response += "¿Puedes intentar con una dirección más detallada, incluyendo referencias?"
                        return response
                    else:
                        return f"No pude validar la dirección '{delivery_address}'. Por favor, asegúrate de que esté en el formato 'Calle Número, Colonia, Municipio'."

            if info_parts:
                return f"Guardé {', '.join(info_parts)}"
            else:
                return "No había información para actualizar"

    async def confirm_order(self) -> str:
        """
        Confirms the final order. This tool is now simpler and just validates the state.
        It returns a clear success or failure message for the conversational LLM to handle.
        """
        print(f"[TOOL] confirm_order")

        # Check for missing info
        missing_info = []
        if not self.call_state.user_name:
            missing_info.append("tu nombre")
        if not self.call_state.user_phone:
            missing_info.append("tu número de teléfono")
        if not self.call_state.order_type:
            missing_info.append("el tipo de pedido")
        if (
            self.call_state.order_type == "delivery"
            and not self.call_state.delivery_address
        ):
            missing_info.append("tu dirección de entrega")

        if missing_info:
            result = f"Falla: Faltan información requerida: {', '.join(missing_info)}."
            self._record_tool_call("confirm_order", result)
            return f"Para confirmar tu orden, necesito {', '.join(missing_info)} 📝"

        # If all info is present, proceed with validation
        validation_result = await self.validator.validate_order(self.call_state)
        if not validation_result.get("valid"):
            errors = validation_result.get(
                "errors", ["error de validación desconocido"]
            )
            result = f"Hay unos problemas con tu orden, ¿me ayudas a resolverlos :)? {'; '.join(errors)}."
            self._record_tool_call("confirm_order", result)
            return result

        # If everything is perfect, return a success message.
        # The final message to the user will be crafted by the conversational LLM.
        result = "Éxito: Toda la información está presenta y la orden es válida."
        self._record_tool_call("confirm_order", result)

        return await self.finalize_order(validation_result["validated_order"])

    async def reset_order(self) -> str:
        """Reset the current order and start fresh."""
        print(f"[TOOL] reset_order")

        async with self.call_state._lock:
            # Clear order-related state but keep customer info
            items_count = len(self.call_state.items)
            self.call_state.items.clear()
            self.call_state.delivery_address = None
            self.call_state.delivery_distance_km = None
            self.call_state.delivery_fee = None
            # self.call_state.delivery_time_minutes = None
            self.call_state.formatted_address = None
            # Keep user_name and user_phone for convenience

            if items_count > 0:
                result = f"Orden reiniciada - eliminé {items_count} productos"
                self._record_tool_call("reset_order", result)
                return f"✅ Perfecto! Eliminé tu orden anterior ({items_count} productos). ¿Qué te gustaría pedir ahora?"
            else:
                result = "Orden reiniciada - no había productos"
                self._record_tool_call("reset_order", result)
                return "✅ Listo para tomar tu orden. ¿Qué te gustaría pedir?"

    async def finalize_order(self, validated_order: dict) -> str:
        """
        Sends the confirmed order to the real POS system.
        """
        print(f"[TOOL] finalize_order")
        from app.services.pos_api import send_order_to_pos

        if not self.call_state.items or not validated_order:
            return "Failure: Not enough information to finalize the order."

        try:
            # Call the real POS API function
            pos_result = await send_order_to_pos(
                validated_order=validated_order, call_state=self.call_state
            )

            if pos_result.get("success"):
                order_id = pos_result.get("order_id")
                tracking_url = pos_result.get("tracking_url")

                # Clear the order state after a successful submission
                self.call_state.items.clear()
                self.call_state.delivery_address = None
                self.call_state.delivery_distance_km = None
                self.call_state.delivery_fee = None
                # self.call_state.delivery_time_minutes = None
                self.call_state.formatted_address = None

                result = f"Success: Order finalized with ID {order_id}."
                self._record_tool_call("finalize_order", result)

                final_msg = (
                    f"🚀 ¡Tu orden ha sido confirmada y enviada a la cocina!\n\n"
                    f"📋 Número de orden: {order_id}\n"
                    f"📍 Puedes seguir tu pedido aquí: {tracking_url}\n\n"
                    f"¡Gracias por elegir {self.restaurant_config['name'] if self.restaurant_config else 'Rocket Pizza'}! 🍕"
                )
                return final_msg
            else:
                error = pos_result.get("error", "Unknown POS error")
                result = f"Failure: The order could not be sent to the restaurant. Reason: {error}"
                self._record_tool_call("finalize_order", result)
                return result

        except Exception as e:
            print(f"[ORDER FINALIZATION ERROR] {e}")
            return "Failure: An unexpected technical problem occurred while finalizing your order."

    async def process_message(self, message: str) -> str:
        """
        Process incoming WhatsApp message and return response.
        This is the main entry point that maintains the agent's pattern.
        """
        # Log incoming message
        self.call_state.conversation_log.append(
            {
                "timestamp": datetime.now().isoformat(),
                "speaker": "user",
                "message": message,
            }
        )

        # Keep conversation log manageable (last 10 messages)
        if len(self.call_state.conversation_log) > 10:
            self.call_state.conversation_log = self.call_state.conversation_log[-10:]
            
        if self.call_state.items:
            items_detail = ", ".join(
                [f"{item.quantity}x{item.name}" for item in self.call_state.items[:2]]
            )
            if len(self.call_state.items) > 2:
                items_detail += f", +{len(self.call_state.items)-2} more"

        print(
            f"💬 USER INPUT | {message}"
        )

        # Build fresh instructions with current state
        system_prompt = self._build_instructions()

        # Prepare current user message
        current_user_message = self.call_state.conversation_log[-1]["message"]

        # Create function declarations for Gemini (using proper Gemini format)
        function_declarations = [
            types.FunctionDeclaration(
                name="add_item_to_order",
                description="Agrega un artículo al pedido. Usar cuando el cliente pide un nuevo producto.",
                parameters={
                    "type": "object",
                    "properties": {
                        "item_id": {
                            "type": "string",
                            "description": "El ID EXACTO del producto del menú (ej: 'rocket', 'pizza_planetaria'). NUNCA uses nombres, solo IDs.",
                        },
                        "quantity": {"type": "integer", "description": "Cantidad del producto (default: 1)"},
                    },
                    "required": ["item_id"],
                }
            ),
            types.FunctionDeclaration(
                name="add_modifier_to_item",
                description="Agrega modificadores a un artículo que ya está en la orden y está incompleto.",
                parameters={
                    "type": "object",
                    "properties": {
                        "item_id": {
                            "type": "string",
                            "description": "El ID EXACTO del item a modificar que aparece después de 📍 en PENDIENTE (ej: 'pizza_planetaria').",
                        },
                        "modifier_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Lista de IDs EXACTOS de modificadores que están entre comillas `` en PENDIENTE. Ej: ['pepperoni', 'jamon', 'salchicha_italiana']. Si el cliente dice 'pepperoni, jamón y salchicha italiana', usa todos los IDs correspondientes en una sola llamada.",
                        },
                    },
                    "required": ["item_id", "modifier_ids"],
                }
            ),
            types.FunctionDeclaration(
                name="remove_modifier_from_item",
                description="Quita modificadores de un artículo que ya está en la orden.",
                parameters={
                    "type": "object",
                    "properties": {
                        "item_id": {
                            "type": "string",
                            "description": "El ID EXACTO del item a modificar (ej: 'pizza_planetaria').",
                        },
                        "modifier_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Lista de IDs EXACTOS de modificadores a quitar que aparecen después de 'Mods:' en ORDEN ACTUAL.",
                        },
                    },
                    "required": ["item_id", "modifier_ids"],
                }
            ),
            types.FunctionDeclaration(
                name="remove_item_from_order",
                description="Quitar productos del pedido",
                parameters={
                    "type": "object",
                    "properties": {
                        "item_description": {
                            "type": "string",
                            "description": "Descripción del producto a quitar",
                        },
                        "quantity": {
                            "type": "integer",
                            "description": "Cantidad a quitar (default: 1)",
                        },
                    },
                    "required": ["item_description"],
                }
            ),
            types.FunctionDeclaration(
                name="update_customer_info",
                description="Guardar información del cliente proporcionada por él",
                parameters={
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "description": "Nombre del cliente",
                        },
                        "phone": {
                            "type": "string",
                            "description": "Teléfono del cliente",
                        },
                        "order_type": {
                            "type": "string",
                            "description": "Tipo de pedido (pickup, delivery, instore)",
                        },
                        "delivery_address": {
                            "type": "string",
                            "description": "Dirección de entrega (solo para delivery)",
                        },
                    },
                }
            ),
            types.FunctionDeclaration(
                name="confirm_order",
                description="Confirmar y validar el pedido final",
                parameters={"type": "object", "properties": {}}
            ),
            types.FunctionDeclaration(
                name="reset_order",
                description="Reiniciar la orden actual y empezar de nuevo",
                parameters={"type": "object", "properties": {}}
            ),
        ]

        # Create the tool wrapper
        tools = [types.Tool(function_declarations=function_declarations)]

        try:

            print(
                f"🧠 LLM REQUEST | Message: '{current_user_message}' | State: {self._serialize_call_state_for_logging()}"
            )

            # Prepare contents for the new API format
            # System prompt should be passed separately via config
            contents = []
            
            conversation_window = self.call_state.conversation_log[-7:-1] if len(self.call_state.conversation_log) > 6 else self.call_state.conversation_log[:-1]
            
            for msg in conversation_window:
                role = "user" if msg["speaker"] == "user" else "model"
                contents.append(types.Content(role=role, parts=[types.Part(text=msg["message"])]))
            
            # Add current message
            contents.append(types.Content(role="user", parts=[types.Part(text=current_user_message)]))

            response = await self.gemini_client.aio.models.generate_content(
                model=self.model_name,
                contents=contents,
                config=types.GenerateContentConfig(
                    tools=tools,
                    system_instruction=system_prompt
                ),
            )

            response_part = response.candidates[0].content.parts[0]
            bot_response = ""
            direct_response = None

            # Check if any part contains a function call
            has_function_call = any(part.function_call for part in response.candidates[0].content.parts)
            
            if has_function_call:
                tool_responses = []

                for part in response.candidates[0].content.parts:
                    if part.function_call:
                        function_name = part.function_call.name
                        arguments = dict(part.function_call.args)
                        print(f"🔧 TOOL CALL | {function_name} | Args: {arguments}")

                        tool_map = {
                            "add_item_to_order": self.add_item_to_order,
                            "add_modifier_to_item": self.add_modifier_to_item,
                            "remove_modifier_from_item": self.remove_modifier_from_item,
                            "remove_item_from_order": self.remove_item_from_order,
                            "update_customer_info": self.update_customer_info,
                            "confirm_order": self.confirm_order,
                            "reset_order": self.reset_order,
                        }

                        tool_result = "Error: Tool not found"
                        if function_name in tool_map:
                            # Handle optional parameters
                            if function_name == "add_item_to_order" and "quantity" not in arguments:
                                arguments["quantity"] = 1
                            elif function_name == "remove_item_from_order" and "quantity" not in arguments:
                                arguments["quantity"] = 1
                            
                            tool_result = await tool_map[function_name](**arguments)

                        print(
                            f"✅ TOOL RESULT | {function_name} | Result: {str(tool_result)}"
                        )

                        # Check for direct response cases (e.g., address validation)
                        if function_name == "update_customer_info" and (
                            "No pude encontrar" in str(tool_result) or
                            "¡Perfecto! He confirmado tu dirección:" in str(tool_result) or
                            "Google Maps sugiere" in str(tool_result)
                        ):
                            direct_response = str(tool_result)
                            break  # Exit tool loop and respond directly

                        tool_responses.append(
                            types.Part(
                                function_response=types.FunctionResponse(
                                    name=function_name,
                                    response={"result": str(tool_result)},
                                )
                            )
                        )

                if direct_response:
                    bot_response = direct_response
                elif tool_responses:
                    # Send tool results back to the model to get a natural language response
                    print(f"📞 LLM REQUEST 2 (POST-TOOL) | State: {self._serialize_call_state_for_logging()}")
                    
                    # Add tool responses to contents
                    contents.append(types.Content(
                        role="model",
                        parts=response.candidates[0].content.parts
                    ))
                    contents.append(types.Content(
                        role="user",
                        parts=tool_responses
                    ))
                    
                    final_response = await self.gemini_client.aio.models.generate_content(
                        model=self.model_name,
                        contents=contents,
                        config=types.GenerateContentConfig(
                            tools=tools,
                            system_instruction=system_prompt
                        ),
                    )
                    bot_response = final_response.text.strip() if final_response.text else ""

            else:
                # No tool call, just a direct text response
                bot_response = response.text.strip() if response.text else ""

            if not bot_response:
                bot_response = "¿En qué puedo ayudarte? 😊"

            # Log assistant response
            self.call_state.conversation_log.append(
                {
                    "timestamp": datetime.now().isoformat(),
                    "speaker": "assistant",
                    "message": bot_response,
                }
            )
            print(
                f"🤖 BOT RESPONSE | {bot_response}"
            )
            return bot_response

        except Exception as e:
            print(f"Error processing message with Gemini: {e}")
            return "Disculpa, tuve un problema procesando tu mensaje. ¿Podrías intentar de nuevo? 🤖"


class MultiRestaurantConversationManager:
    """
    Manages WhatsApp conversation sessions for multiple restaurants.
    Handles persistence and cleanup of conversations with restaurant-specific routing.
    """

    def __init__(
        self,
        google_api_key: str,
        persistence_path: str = "/data/whatsapp_multi_sessions.json",
    ):
        self.client = genai.Client(api_key=google_api_key)
        self.gemini_model = "gemini-2.5-flash"

        self.persistence_path = persistence_path
        self.sessions: Dict[str, Dict[str, Any]] = self._load_sessions()
        self.restaurant_manager = get_restaurant_manager()

    def _load_sessions(self) -> Dict[str, Dict[str, Any]]:
        """Load persisted sessions from file."""
        try:
            if os.path.exists(self.persistence_path):
                with open(self.persistence_path, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:
            print(f"Error loading sessions: {e}")
        return {}

    def _save_sessions(self):
        """Save sessions to file."""
        try:
            os.makedirs(os.path.dirname(self.persistence_path), exist_ok=True)
            with open(self.persistence_path, "w", encoding="utf-8") as f:
                json.dump(self.sessions, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"Error saving sessions: {e}")

    def _serialize_call_state(self, call_state: CallState) -> Dict[str, Any]:
        """Convert CallState to serializable dict."""
        return {
            "user_name": call_state.user_name,
            "user_phone": call_state.user_phone,
            "phone_number_id": call_state.phone_number_id,
            "restaurant_id": call_state.restaurant_id,
            "items": [item.__dict__ for item in call_state.items],
            "conversation_log": call_state.conversation_log,
            "conversation_start_time": (
                call_state.conversation_start_time.isoformat()
                if call_state.conversation_start_time
                else None
            ),
            "recent_tool_calls": call_state.recent_tool_calls,
            "order_type": call_state.order_type,
            "delivery_address": call_state.delivery_address,
            "delivery_lat": call_state.delivery_lat,
            "delivery_lng": call_state.delivery_lng,
            "delivery_distance_km": call_state.delivery_distance_km,
            "delivery_fee": call_state.delivery_fee,
            # "delivery_time_minutes": call_state.delivery_time_minutes,
            "formatted_address": call_state.formatted_address,
            "payment_link": call_state.payment_link,
            "payment_id": call_state.payment_id,
            # "payment_status": call_state.payment_status,
            # "payment_method": call_state.payment_method,
            "order_total": call_state.order_total,
        }

    def _deserialize_call_state(self, data: Dict[str, Any]) -> CallState:
        """Convert serialized dict back to CallState."""
        call_state = CallState()
        call_state.user_name = data.get("user_name")
        call_state.user_phone = data.get("user_phone")
        call_state.phone_number_id = data.get("phone_number_id")
        call_state.restaurant_id = data.get("restaurant_id")
        call_state.conversation_log = data.get("conversation_log", [])
        call_state.recent_tool_calls = data.get("recent_tool_calls", [])
        call_state.order_type = data.get("order_type")
        call_state.delivery_address = data.get("delivery_address")
        call_state.delivery_lat = data.get("delivery_lat")
        call_state.delivery_lng = data.get("delivery_lng")
        call_state.delivery_distance_km = data.get("delivery_distance_km")
        call_state.delivery_fee = data.get("delivery_fee")
        # call_state.delivery_time_minutes = data.get("delivery_time_minutes")
        call_state.formatted_address = data.get("formatted_address")
        call_state.payment_link = data.get("payment_link")
        call_state.payment_id = data.get("payment_id")
        # call_state.payment_status = data.get("payment_status")
        # call_state.payment_method = data.get("payment_method")
        call_state.order_total = data.get("order_total")

        if data.get("conversation_start_time"):
            call_state.conversation_start_time = datetime.fromisoformat(
                data["conversation_start_time"]
            )

        # Reconstruct items
        for item_data in data.get("items", []):
            call_state.items.append(
                OrderItem(
                    unique_id=item_data.get(
                        "unique_id", f"item_{uuid.uuid4().hex[:6]}"
                    ),  # Add fallback for old data
                    name=item_data.get("name"),
                    item_id=item_data.get("item_id"),
                    quantity=item_data.get("quantity"),
                    description=item_data.get("description"),
                    final_price=item_data.get("final_price"),
                    base_price=item_data.get("base_price", item_data.get("final_price", 0)),  # Fallback for old data
                    modifier_ids=item_data.get("modifier_ids", []),
                    modifier_prices=item_data.get("modifier_prices", {}),
                    is_complete=item_data.get("is_complete", True),
                    missing_modifiers=item_data.get("missing_modifiers", []),
                )
            )

        return call_state

    def _get_session_key(self, phone_number: str, phone_number_id: str) -> str:
        """Generate session key from phone number and restaurant phone number ID."""
        return f"{phone_number}:{phone_number_id}"

    async def get_or_create_session(
        self, phone_number: str, phone_number_id: str
    ) -> WhatsAppAgent:
        """Get existing session or create new one for phone number and restaurant."""
        session_key = self._get_session_key(phone_number, phone_number_id)

        if session_key in self.sessions:
            # Restore existing session
            session_data = self.sessions[session_key]
            call_state = self._deserialize_call_state(session_data["call_state"])
            print(f"Restored session for {phone_number} at {phone_number_id}")
        else:
            # Create new session
            call_state = CallState()
            call_state.conversation_start_time = datetime.now()
            call_state.user_phone = phone_number
            call_state.phone_number_id = phone_number_id
            print(f"Created new session for {phone_number} at {phone_number_id}")

        # Create agent instance
        agent = WhatsAppAgent(phone_number_id, call_state, self.client, self.gemini_model)
        if not call_state.order_type:
            call_state.order_type = "delivery"

        # Store session reference
        self.sessions[session_key] = {
            "call_state": self._serialize_call_state(call_state),
            "last_activity": datetime.now().isoformat(),
            "phone_number_id": phone_number_id,
        }

        return agent

    async def save_session(
        self, phone_number: str, phone_number_id: str, agent: WhatsAppAgent
    ):
        """Save session state after processing."""
        session_key = self._get_session_key(phone_number, phone_number_id)

        if session_key in self.sessions:
            self.sessions[session_key]["call_state"] = self._serialize_call_state(
                agent.call_state
            )
            self.sessions[session_key]["last_activity"] = datetime.now().isoformat()
            self._save_sessions()

    def cleanup_old_sessions(self, max_age_hours: int = 24):
        """Remove sessions older than max_age_hours."""
        current_time = datetime.now()
        to_remove = []

        for session_key, session_data in self.sessions.items():
            last_activity = datetime.fromisoformat(session_data["last_activity"])
            age = current_time - last_activity

            if age.total_seconds() > max_age_hours * 3600:
                to_remove.append(session_key)

        for session_key in to_remove:
            del self.sessions[session_key]
            print(f"Cleaned up old session: {session_key}")

        if to_remove:
            self._save_sessions()

        return len(to_remove)

    def get_restaurant_sessions(self, phone_number_id: str) -> Dict[str, Any]:
        """Get all sessions for a specific restaurant."""
        restaurant_sessions = {}
        for session_key, session_data in self.sessions.items():
            if session_data.get("phone_number_id") == phone_number_id:
                restaurant_sessions[session_key] = session_data
        return restaurant_sessions

    def get_session_stats(self) -> Dict[str, Any]:
        """Get statistics about active sessions."""
        stats = {
            "total_sessions": len(self.sessions),
            "sessions_by_restaurant": {},
            "active_orders": 0,
        }

        for session_key, session_data in self.sessions.items():
            phone_number_id = session_data.get("phone_number_id")
            if phone_number_id:
                restaurant = self.restaurant_manager.get_restaurant_by_phone_id(
                    phone_number_id
                )
                if restaurant:
                    restaurant_name = restaurant["name"]
                    if restaurant_name not in stats["sessions_by_restaurant"]:
                        stats["sessions_by_restaurant"][restaurant_name] = 0
                    stats["sessions_by_restaurant"][restaurant_name] += 1

                    # Count active orders
                    call_state_data = session_data.get("call_state", {})
                    if call_state_data.get("items"):
                        stats["active_orders"] += 1

        return stats
