import json
import os
import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import Iterable, List, Dict, Any, Optional, Tuple
from datetime import datetime
from pathlib import Path
import uuid
import pytz
import httpx

from rapidfuzz import process

from google import genai
from google.genai import types
from google.genai.types import FunctionCallingConfigMode
from .admin_portal import Log
from app.baml_client.sync_client import b
from app.baml_client.types import (
    Menu,
    ProposedOrder,
    TalkInput,
    TalkActionSummary,
    ToolCall,
    ActionPlan,
    ProposedOrderItem,
    ConversationState,
)
from app.services.todo_empanadas_pos import WANSOFT_BACKEND_URL

# Configure BAML logging globally to prevent verbose prompts from appearing
try:
    # Try the BAML client config first
    from baml_client.config import set_log_level, set_log_json_mode, set_log_max_chunk_length
    set_log_level("WARN")
    set_log_json_mode()
    set_log_max_chunk_length()
    print("✅ BAML logging configured via client config: WARN level, no JSON, max 1000 chars")
    
    # Also set environment variables as fallback
    os.environ["BAML_LOG"] = "WARN"
    os.environ["BAML_LOG_JSON_MODE"] = "true"
    os.environ["BAML_LOG_MAX_CHUNK_LENGTH"] = "100"
    print("✅ BAML environment variables set as fallback")
    
except ImportError:
    try:
        # Try direct baml_py import as fallback
        from baml_py.logging import set_log_level as baml_set_log_level
        baml_set_log_level("WARN")
        print("✅ BAML logging configured via baml_py: WARN level")
        
        # Set environment variables
        os.environ["BAML_LOG"] = "WARN"
        os.environ["BAML_LOG_JSON_MODE"] = "true"
        os.environ["BAML_LOG_MAX_CHUNK_LENGTH"] = "100"
        print("✅ BAML environment variables set as fallback")
        
    except ImportError:
        print("⚠️ BAML logging not available, using default logging")
        # Set environment variables anyway as last resort
        os.environ["BAML_LOG"] = "WARN"
        os.environ["BAML_LOG_JSON_MODE"] = "true"
        os.environ["BAML_LOG_MAX_CHUNK_LENGTH"] = "100"

USE_BAML_FLAG = os.getenv("USE_BAML", "true").lower() == "true"
use_baml_available = USE_BAML_FLAG

from app.services.restaurant_manager import (
    get_restaurant_manager,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def serialize(obj):
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    elif isinstance(obj, list):
        return [serialize(item) for item in obj]
    elif isinstance(obj, dict):
        return {k: serialize(v) for k, v in obj.items()}
    elif hasattr(obj, '__dict__'):
        return serialize(vars(obj))
    else:
        return str(obj)  # fallback: convierte a string


def is_restaurant_open(restaurant_config: Dict[str, Any]) -> Tuple[bool, str]:
    """
    Checks if the restaurant is currently open based on its operating hours and timezone.

    Args:
        restaurant_config: The configuration dictionary for the restaurant.

    Returns:
        A tuple containing:
        - bool: True if the restaurant is open, False otherwise.
        - str: A formatted string of the operating hours.
    """
    tz_str = restaurant_config.get("timezone")
    if not tz_str:
        return True, ""  # Assume open if no timezone is set

    try:
        tz = pytz.timezone(tz_str)
    except pytz.UnknownTimeZoneError:
        logger.error(f"Unknown timezone: {tz_str}")
        return True, ""  # Assume open if timezone is invalid

    now = datetime.now(tz)
    current_day = now.strftime('%A').lower()
    operating_hours = restaurant_config.get("operating_hours", {})
    day_hours = operating_hours.get(current_day)

    hours_str_parts = []
    days_of_week = ['monday', 'tuesday', 'wednesday',
                    'thursday', 'friday', 'saturday', 'sunday']
    for day in days_of_week:
        hours = operating_hours.get(day)
        if hours:
            try:
                open_time_dt = datetime.strptime(hours['open'], '%H:%M').time()
                close_time_dt = datetime.strptime(
                    hours['close'], '%H:%M').time()
                open_formatted = open_time_dt.strftime('%I:%M %p')
                close_formatted = close_time_dt.strftime('%I:%M %p')
                # Spanish day names
                day_map = {
                    'monday': 'Lunes', 'tuesday': 'Martes', 'wednesday': 'Miércoles',
                    'thursday': 'Jueves', 'friday': 'Viernes', 'saturday': 'Sábado', 'sunday': 'Domingo'
                }
                hours_str_parts.append(
                    f"{day_map[day]}: {open_formatted} - {close_formatted}")
            except (ValueError, KeyError):
                continue  # Skip malformed entries

    full_hours_str = "\n".join(hours_str_parts)

    if not day_hours:
        return False, full_hours_str

    try:
        open_time = datetime.strptime(day_hours["open"], "%H:%M").time()
        close_time = datetime.strptime(day_hours["close"], "%H:%M").time()
    except (ValueError, KeyError):
        return False, full_hours_str  # Closed if hours are malformed

    current_time = now.time()

    # Handle overnight hours (e.g., open 22:00, close 02:00)
    if open_time > close_time:
        is_open = current_time >= open_time or current_time < close_time
    else:
        is_open = open_time <= current_time < close_time

    return is_open, full_hours_str


@dataclass
class ActionSummary:
    """A structured summary of a single action taken by the Logic LLM."""
    tool_name: str
    tool_args: Dict[str, Any]
    tool_result: str

@dataclass
class TalkLLMInput:
    """The complete briefing passed from the logic stage to the talk stage."""
    executed_actions: List[ActionSummary] = field(default_factory=list)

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
    formatted_address: Optional[str] = None
    # Suggested address from Google Maps (for when validation fails but has suggestion)
    suggested_address: Optional[str] = None
    # Payment tracking fields
    payment_link: Optional[str] = None
    payment_id: Optional[str] = None
    # payment_status: Optional[str] = None  # "pending", "paid", "failed"
    # payment_method: Optional[str] = "cash"  # "cash", "card"
    order_total: Optional[float] = None
    order_confirmed_in_pos: bool = False  # Track if order was successfully sent to POS
    # Extended session context for external systems
    last_order_id: Optional[str] = None
    last_order_status: Optional[str] = None  # accept | deny | ready | sent | delivered | cancelled
    order_status_history: List[Dict[str, Any]] = field(default_factory=list)
    outbound_messages: List[Dict[str, Any]] = field(default_factory=list)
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
            print("[VALIDATION] 🕵️ Sending mapping")
            if use_baml_available:
                proposed = b.MapOrderToIds(
                    menu=Menu(raw_text=menu_str),
                    order_text=order_str,
                )
                return proposed.model_dump()
            else:
                response = await self.gemini_client.aio.models.generate_content(
                    model=self.model_name,
                    contents=[types.Content(role="user", parts=[types.Part(text=prompt)])],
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
            modifier_ids = item_proposal.get("modifiers") or []
            if modifier_ids:  # Check if modifier_ids is not empty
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
            
            if modifier_ids:  # Check if modifier_ids is not None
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
    BAML-backed fuzzy match for a spoken item name in the menu.
    Returns: Tuple of (item_id, item_name, price) if found, None otherwise
    """
    if not use_baml_available:
        # Fallback simple exact scan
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

    # Build a compact text menu for matching context
    lines: List[str] = []
    for category in menu_data.get("categories", []):
        for item in category.get("items", []):
            lines.append(f"{item['id']} | {item['name']} | {item.get('price', 0)}")
    menu_text = "\n".join(lines)

    # Reuse MapOrderToIds to align with typed outputs: provide a crafted order_text
    # so the LLM returns a ProposedOrder with one best item when possible.
    order_text = f"Sugerir el ID exacto para: {spoken} (si hay coincidencia)"
    proposed = b.MapOrderToIds(menu=Menu(raw_text=menu_text), order_text=order_text)
    if proposed and proposed.items:
        first = proposed.items[0]
        # Find the referenced item details to get price and name
        for category in menu_data.get("categories", []):
            for it in category.get("items", []):
                if it["id"] == first.item_id:
                    return (it["id"], it["name"], it.get("price", 0.0))
    return None


def find_best_match(description: str, items: List[OrderItem]) -> Optional[OrderItem]:
    """
    BAML-backed best match for an in-cart OrderItem based on a free-text description.
    """
    if not items:
        return None
    if not use_baml_available:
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

    if use_baml_available:
        # Provide only the items currently in cart as the searchable universe
        lines: List[str] = []
        for it in items:
            lines.append(f"{it.item_id} | {it.name} | {it.description}")
        menu_text = "\n".join(lines)
        order_text = f"Selecciona el ID del ítem que corresponde a: {description}"
        try:
            proposed = b.MapOrderToIds(menu=Menu(raw_text=menu_text), order_text=order_text)
            if proposed and proposed.items:
                chosen_id = proposed.items[0].item_id
                for it in items:
                    if it.item_id == chosen_id:
                        return it
        except Exception:
            pass
        return None
    return None


def suggest_similar_items(spoken: str, menu_data: Dict[str, Any]) -> List[str]:
    """Suggest similar menu items using BAML for robust matching."""
    if not use_baml_available:
        all_items = []
        for category in menu_data.get("categories", []):
            for item in category.get("items", []):
                all_items.append((item["name"], item["id"]))
        item_names = [item[0].lower() for item in all_items]
        results = process.extract(spoken.lower(), item_names, score_cutoff=40, limit=3)
        if results:
            return [result[0] for result in results]
        return []

    lines: List[str] = []
    for category in menu_data.get("categories", []):
        for item in category.get("items", []):
            lines.append(f"{item['id']} | {item['name']}")
    menu_text = "\n".join(lines)

    # Ask for multiple candidates; the BAML function will still return ProposedOrder.
    order_text = f"Sugerir hasta 3 IDs más cercanos a: {spoken}"
    proposed = b.MapOrderToIds(menu=Menu(raw_text=menu_text), order_text=order_text)
    names: List[str] = []
    if proposed and proposed.items:
        for item in proposed.items[:3]:
            # resolve names from menu
            for category in menu_data.get("categories", []):
                for it in category.get("items", []):
                    if it["id"] == item.item_id:
                        names.append(it["name"])
                        break
    return names


class WhatsAppAgent:
    """
    WhatsApp restaurant agent with dynamic instruction building for multiple restaurants.
    Preserves the intelligent patterns from the voice agent with multi-restaurant support.
    """
    
    # Configuration constants
    TALK_LLM_MAX_CONVERSATION_MESSAGES = 15  # Limit conversation history for Talk LLM

    def __init__(
        self,
        phone_number_id: str,
        call_state: CallState,
        gemini_client: genai.Client,
        model_name: str = "gemini-2.5-flash-preview-05-20",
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
        self.admin_portal_logs: list[Log] = []
        self.with_logs: bool = False

        if not self.restaurant_config:
            raise ValueError(
                f"No restaurant configuration found for phone number ID: {phone_number_id}"
            )

        self.call_state.restaurant_id = self.restaurant_config["id"]
        self.menu_data = self.restaurant_config["menu_data"]
        self.validator = OrderValidator(self.menu_data, self.gemini_client, self.model_name)

        print(f"WhatsApp Agent initialized for {self.restaurant_config['name']}")

    def _build_logic_prompt(self) -> str:
        """Builds the system prompt for the 'Logic LLM', focused on state, rules, and tool usage."""
        if self.restaurant_config is None:
            return "Error: Restaurant not configured."

        # Section 1: Core Mission & Rules
        instructions = """Eres el cerebro lógico de un sistema de pedidos de restaurante. Tu función es analizar el estado y el mensaje del usuario para decidir qué acciones tomar y qué instrucciones dar al agente de conversación.

REGLAS FUNDAMENTALES:
1.  **SIEMPRE RESPONDE CON LLAMADAS A HERRAMIENTAS.** No generes texto directo.
2.  **PUEDES Y DEBES LLAMAR A MÚLTIPLES HERRAMIENTAS EN PARALELO** cuando sea necesario.
3.  **INSTRUCCIONES AL AGENTE DE CONVERSACIÓN:** Usa `provide_direct_response_instruction` para dar instrucciones claras y estructuradas al agente que habla con el usuario. NO escribas mensajes de usuario, escribe instrucciones para el agente.
4.  **DETECCIÓN DE INTENCIÓN:** Cuando el usuario pregunte sobre el estado del pedido ("está confirmado?", "qué falta?", "cuánto cuesta?"), SIEMPRE debes incluir una instrucción de estado completo.
5.  **PRECISIÓN:** Usa los IDs exactos del menú y del estado del pedido.
6.  **CONTEXTO DEL TALK LLM:** El agente de conversación YA TIENE el estado completo del pedido (items, precios, total, información faltante) pero NO TIENE EL MENÚ. Si necesitas que muestre información del menú, debes incluirla completa en tu instrucción.
7.  **INCLUYE PRÓXIMO PASO:** En tus instrucciones al Talk LLM, SIEMPRE indica qué debe ser el próximo paso. Ejemplos: "and ask what size they want", "and request delivery address", "and ask what else they want to order".
8.  **ESTADO DE CONFIRMACIÓN CRÍTICO:** Cuando el estado muestra "order_confirmed_in_pos: False", NUNCA instruyas al Talk LLM a decir que el pedido está listo o confirmado. SIEMPRE debe indicar que falta confirmar el pedido para enviarlo a cocina.

EJEMPLOS DE INSTRUCCIONES CORRECTAS:
❌ INCORRECTO: "¿Qué tipo de refrescos te gustaría añadir? Tenemos Coca Cola..."
✅ CORRECTO: "Ask user to specify drink types. Available options: Coca Cola Regular, Sprite, Fanta. User requested 6 drinks total."

❌ INCORRECTO: "Tu pedido está listo"
✅ CORRECTO: "Inform user their order is complete but NOT confirmed yet. Total: $845. Need delivery address to proceed with confirmation."

❌ INCORRECTO PARA PICKUP: "User provided name. Order ready for pickup."
✅ CORRECTO PARA PICKUP: "User provided name. Show order summary. Order is NOT confirmed yet. Ask if they want to confirm to send to kitchen."

✅ CORRECTO SIMPLIFICADO: "Show complete order summary with all items and total. Emphasize order is NOT confirmed yet and ask what's needed to proceed."
✅ CORRECTO SIMPLIFICADO: "User asking about order status. Show current cart summary, what's missing, and next step to confirm."
✅ CORRECTO CON PRÓXIMO PASO: "Added pizza to cart successfully. Ask user what size they want for their pizza."
✅ CORRECTO CON PRÓXIMO PASO: "Item configured completely. Ask if user wants to add more items to cart."
❌ INCORRECTO: "Show the user our pizza menu."

NUEVA FUNCIONALIDAD - MODIFICADORES OPCIONALES:
Ahora puedes agregar items CON modificadores en la misma llamada si el cliente los especifica. Ejemplos:
• Cliente: "quiero una pizza kriptonita con orilla de queso" → `add_item_to_order('kriptonita', modifier_ids=['orilla_mozarella'])`
• Cliente: "dame una pizza planetaria con pepperoni y jamón" → `add_item_to_order('pizza_planetaria', modifier_ids=['pepperoni', 'jamon'])`
• El sistema procesará automáticamente los modificadores válidos y reportará éxitos/fallos
• Si quedan modificadores requeridos pendientes, el item quedará incompleto y deberás usar `add_modifier_to_item()` después

IMPORTANTE - INGREDIENTES REGULARES VS EXTRAS:
• Grupo "ingredientes": Hasta 3 ingredientes incluidos (gratis). IDs: 'pepperoni', 'jamon', 'salchicha_italiana', 'champinones', etc.
• Grupo "ingredientes_extra": Para porciones adicionales ($35 c/u). IDs terminan en '_extra': 'pepperoni_extra', 'jamon_extra', etc.
• Si el cliente quiere "doble pepperoni", agrega 'pepperoni' en ingredientes Y 'pepperoni_extra' en extras
• Si el pedido ya tiene los 3 ingredientes incluidos y el cliente quiere agregarle más, debe usar ingredientes_extra
• NUNCA agregues el mismo ID dos veces. Usa la versión _extra para porciones adicionales

AGREGAR INGREDIENTES A PIZZAS INCOMPLETAS:
• Si el cliente menciona ingredientes para una pizza que ya tiene algunos ingredientes pero está incompleta (ej: solo le falta orilla), USA `add_modifier_to_item` con el ID del ingrediente
• Ejemplo: Pizza Planetaria incompleta (solo falta orilla) + cliente dice "champiñones" → `add_modifier_to_item('pizza_planetaria', modifier_ids=['champinones'])`
• El sistema tiene fuzzy matching para ingredientes. "champiñones" se corregirá automáticamente a "champinones"
• NO recrees toda la pizza, solo agrega el ingrediente nuevo
Y SIEMPRE SÉ BIEN EXPLÍCITO CON TU RESPUESTA Y LO QUE HICISTE, PARA QUE TALK LLM PUEDA EXPLICÁRSELO CORRECTAMENTE AL CLIENTE

✅ CORRECTO CON MENÚ: "Show pizza categories: ESTELARES (pizzas especiales) - Supernova $260, Venus $260, Rocket $260. ARMA TU PIZZA (personalizable) - desde $130. Ask what interests them."
"""
        
        # Section 2: All logical context
        supported_order_types = self.restaurant_config.get("supported_order_types", ["pickup"])
        context_str = f"TIPOS DE PEDIDO SOPORTADOS: {', '.join(supported_order_types)}\n"

        # Menu overview with item names and prominent IDs
        menu_str = "MENÚ:\n"
        for category in self.menu_data.get("categories", []):
            menu_str += f"\n**{category['name']}**:\n"
            items = category.get("items", [])
            if len(items) <= 8:  # Show all items if 8 or fewer
                for item in items:
                    description = item.get('description', '')
                    price = item.get('price', 0)

                    # Check if the item has required modifier groups to determine if price is variable
                    has_required_modifiers = False
                    if "default_modifier_groups" in category:
                        for group_id in category["default_modifier_groups"]:
                            for group in self.menu_data.get("modifier_groups", []):
                                if group["id"] == group_id and group.get("required", False):
                                    has_required_modifiers = True
                                    break
                            if has_required_modifiers:
                                break
                    
                    price_str = f"${price}"
                    # Special handling for Estelares: Show prices by size from tamano modifiers
                    if category['name'] == "ESTELARES" and price == 0:
                        tamano_group = next((g for g in self.menu_data.get("modifier_groups", []) if g["id"] == "tamano"), None)
                        if tamano_group:
                            size_prices = [f"{opt['name']} ${opt['price']}" for opt in tamano_group.get("items", [])]
                            price_str = f"({' / '.join(size_prices)})"
                        else:
                            price_str = "(precio según tamaño)"
                    if price == 0 and has_required_modifiers:
                        # Find the first required modifier group to hint at what determines the price
                        first_required_group_name = "opciones"
                        if "default_modifier_groups" in category:
                            for group_id in category["default_modifier_groups"]:
                                for group in self.menu_data.get("modifier_groups", []):
                                    if group["id"] == group_id and group.get("required", False):
                                        first_required_group_name = group.get("name", "opciones").lower()
                                        break
                                if first_required_group_name != "opciones":
                                    break
                        price_str = f"(precio según {first_required_group_name})"

                    menu_str += f"- {item['name']} → ID:`{item['id']}` - {price_str} - {description}\n"
            else:  # Compact display for larger categories
                # Show first 6 items
                for item in items:
                # for item in items[:6]:
                    description = item.get('description', '')
                    menu_str += f"- {item['name']} → ID:`{item['id']}` - ${item['price']} - {description}\n"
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

                    self._add_admin_portal_log({
                        "type": "system",
                        "title": "[Logic]: Pending groups",
                        "body": pending_modifiers
                    })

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
            elif self.call_state.suggested_address:
                customer_str += f"🔍 DIRECCIÓN SUGERIDA PENDIENTE: '{self.call_state.suggested_address}'\n"
                customer_str += "    ⚠️ Usuario debe confirmar si esta dirección es correcta\n"
                customer_str += "    💡 Si usuario confirma → usa confirm_suggested_address()\n"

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

        # Order status section
        order_status_str = "\nESTADO DEL PEDIDO:\n"
        if hasattr(self.call_state, 'order_confirmed_in_pos') and self.call_state.order_confirmed_in_pos:
            order_status_str += "✅ CONFIRMADO - Pedido enviado a cocina\n"
        elif self.call_state.items and not any(item.missing_modifiers for item in self.call_state.items):
            order_status_str += "📋 LISTO PARA CONFIRMAR - Usa confirm_order() para enviar a cocina\n"
        else:
            order_status_str += "⏳ EN PROCESO - Falta completar modificadores\n"
        
        # Add last order information for cancellation context
        if self.call_state.last_order_id:
            order_status_str += f"\nÚLTIMA ORDEN: {self.call_state.last_order_id} (Estado: {self.call_state.last_order_status})\n"
            order_status_str += "⚠️ IMPORTANTE: Si usuario quiere cancelar, usa request_order_cancel()\n"

        guidelines = f"""
REGLAS IMPORTANTES:
• SIEMPRE usa IDs exactos (los que están entre `backticks`)
• Para items: usa ITEM_ID del menú (ej: `pizza_planetaria`)
• Para modificadores: usa MODIFIER_IDs de PENDIENTE (ej: `pepperoni`, `orilla_mozarella`)
• MAPEO DE TAMAÑOS: "grande" = `tamano_galactica`, "familiar"/"extra grande" = `tamano_universal`
• NUNCA instruyas al agente que diga "confirmado" o "todo listo" sin que confirm_order() haya retornado success=True
• Para items con precio variable (mostrados como "(precio según ...)"), SIEMPRE incluye en tu instrucción al Talk LLM que el precio final depende de las opciones seleccionadas, y lista los precios por opción si es relevante (ej: precios por tamaño).
• Si el input del usuario es parcial (ej. "mediana" pero sin ítem), instrúyele al Talk LLM que confirme lo que sí se entendió y que pida la información faltante. NO ignores el contexto parcial.
"""

        # Restaurant-specific rules
        if self.restaurant_config and self.restaurant_config.get('id') == 'rocket_pizza':
            guidelines += """
• ESPECÍFICO PARA ESTELARES: Todos los items en ESTELARES tienen precios por tamaño: Mediana Estelar $260, Grande Estelar $280, Familiar Estelar $300. SIEMPRE usa estos precios cuando menciones o respondas sobre precios de Estelares. NO confundas con precios de Arma Tu Pizza.
• Ejemplo para Estelares: Si preguntan por precio de 'rocket', instruye: "Precio según tamaño: Mediana Estelar $260, Grande Estelar $280, Familiar Estelar $300. Ask which size they want."
• MANEJO DE PEDIDOS CON TAMAÑO: Si el usuario especifica tamaño al pedir (ej: "sunfire mediana", "rocket grande"), USA add_item_to_order CON modifier_ids. ES OBLIGATORIO.
  - "mediana" → modifier_ids=['tamano_planetaria']
  - "grande" → modifier_ids=['tamano_galactica']
  - "familiar" → modifier_ids=['tamano_universal']
• EJEMPLO DE LLAMADA #1: si el usuario pide "una rocket grande", la llamada DEBE ser add_item_to_order(item_id='rocket', modifier_ids=['tamano_galactica'])
• EJEMPLO DE LLAMADA #2: si el usuario pide "sunfire mediana y supernova grande", las llamadas DEBEN ser add_item_to_order(item_id='sunfire', modifier_ids=['tamano_planetaria']) y LUEGO add_item_to_order(item_id='supernova', modifier_ids=['tamano_galactica']).
"""

        guidelines += f"""
FLUJO DE ACCIONES:
1. Si hay PENDIENTE → completa con `add_modifier_to_item(item_id, modifier_ids)`
2. Cliente pide nuevo item:
   - Sin modificadores → `add_item_to_order(item_id)`
   - CON modificadores específicos → `add_item_to_order(item_id, modifier_ids=['mod1', 'mod2'])` 
     Ejemplo: "dame una pizza kriptonita con orilla de queso" → `add_item_to_order('kriptonita', modifier_ids=['orilla_mozarella'])`
3. Cliente quiere cambiar → `remove_modifier_from_item(item_id, modifier_ids)` o `add_modifier_to_item(item_id, modifier_ids)`
4. UBICACIONES COMPARTIDAS: Si mensaje comienza con "[UBICACIÓN]" → `process_location_coordinates(latitude, longitude, name, address)`
   - Extrae las coordenadas del formato: "[UBICACIÓN] 📍 Nombre | 🏠 Dirección | 📐 lat, lng"
   - Parse los números de latitud y longitud desde "📐 lat, lng"
5. DIRECCIÓN SUGERIDA: Si hay DIRECCIÓN SUGERIDA PENDIENTE y usuario confirma → `confirm_suggested_address()`

IMPORTANTE - TIPO DE PEDIDO:
• SIEMPRE pregunta el tipo de pedido (delivery o pickup) antes de confirmar la orden
• Si el usuario no ha especificado tipo de pedido, usa: update_customer_info(order_type="delivery") o update_customer_info(order_type="pickup")
• Para PICKUP: La dirección se asigna automáticamente (dirección del restaurante)
• Para DELIVERY: Necesitas solicitar la dirección de entrega del cliente
• INTERPRETACIÓN DE RESPUESTAS DEL USUARIO:
  - "recoger", "pasar por él", "en tienda", "pickup" → update_customer_info(order_type="pickup")
  - "a domicilio", "entrega", "delivery", "que me lo traigan" → update_customer_info(order_type="delivery")
6. Todo completo → `confirm_order()` para enviar a cocina

INSTRUCCIONES DE ESTADO OBLIGATORIAS:
Cuando el usuario pregunte sobre el pedido ("está confirmado?", "qué falta?", "cuánto es?"), usa instrucciones simplificadas como:
• "Show complete order summary and ask what's needed to proceed" - El Talk LLM ya tiene todos los detalles
• "User asking about confirmation status - show order state and next steps" 
• "Display current cart with total and explain how to complete order"
NO necesitas listar nada del estado del pedido, el Talk LLM ya los tiene en su contexto.
SIEMPRE incluye el próximo paso en tu instrucción.

CANCELACIÓN DE ÓRDENES:
• Si el usuario quiere cancelar una orden Y hay `last_order_id` en el estado → USA `request_order_cancel()`
• Si el usuario quiere cancelar una orden PERO NO hay `last_order_id` → usa `provide_direct_response_instruction` con "Inform user there is no previous order to cancel. Ask if they want to start a new order."
• NUNCA uses `provide_direct_response_instruction` para cancelación cuando existe `last_order_id` - SIEMPRE usa `request_order_cancel()`
• El tool `request_order_cancel()` maneja automáticamente timeouts y validaciones

UBICACIONES:
"""
        locations = self.restaurant_manager.get_locations(self.phone_number_id)
        for location in locations:
            guidelines += f"- {location['name']}: {location['address']}\n"

        # Section 6: External conversation/context memory (placeholder)
        past_context_snippet = self._fetch_past_conversation_context()
        past_orders_snippet = self._fetch_past_orders()

        # Combine all sections
        full_prompt = (
            instructions
            + context_str
            + menu_str
            + order_str
            + customer_str
            + order_status_str
            + tool_history_str
            + ("\n\n[PAST CONTEXT]\n" + past_context_snippet if past_context_snippet else "")
            + ("\n\n[PAST ORDERS]\n" + past_orders_snippet if past_orders_snippet else "")
            + guidelines
        )
        return full_prompt

    def _fetch_past_conversation_context(self) -> str:
        """Placeholder: fetches past messages/metadata for the current phone number.
        In production this will call an external service similar to get_conversation_by_phone.
        Returns a concise string that the Logic LLM can use as additional context.
        """
        # Try external ADMIN API first, then fallback to local log
        try:
            admin_endpoint = os.getenv("ADMIN_API_ENDPOINT")
            admin_key = os.getenv("ADMIN_API_KEY")
            customer_phone = (self.call_state.user_phone or "").strip()
            if not admin_endpoint or not admin_key or not customer_phone:
                raise RuntimeError("Missing admin endpoint/key or phone")

            # Normalize business_id expected by external API
            restaurant_id = (self.restaurant_config or {}).get("id", "")
            # Map internal ids → external business ids
            business_map = {
                "rocket_pizza": "rocket-pizza-mty",
                "todo_empanadas": "todo_empanadas",
            }
            business_id = business_map.get(restaurant_id, restaurant_id)
            if not business_id:
                raise RuntimeError("Missing business id")

            # Digits-only phone
            digits_phone = "".join([c for c in customer_phone if c.isdigit()])
            if not digits_phone:
                raise RuntimeError("Missing digits phone")

            # Build URL and call
            base = admin_endpoint.rstrip("/")
            url = f"{base}/messages/my/{business_id}/{digits_phone}"
            resp = httpx.post(url, json={"key": admin_key}, timeout=2.5)
            if resp.status_code != 200:
                raise RuntimeError(f"admin api {resp.status_code}")
            data = resp.json()
            messages = (
                data.get("data", {}).get("messages", []) if isinstance(data, dict) else []
            )
            if not messages:
                raise RuntimeError("no messages returned")

            # Format compact transcript (latest first limited)
            parts: List[str] = []
            for m in messages[-20:]:
                role = m.get("inception")
                speaker = "assistant" if role == "ai" else "user"
                text = m.get("text", "")
                parts.append(f"{speaker}: {text}")
            return "\n".join(parts)
        except Exception:
            try:
                log = self.call_state.conversation_log[-8:]
                if not log:
                    return ""
                parts = []
                for m in log:
                    parts.append(f"{m.get('speaker')}: {m.get('message')}")
                return "\n".join(parts)
            except Exception:
                return ""
    
    def _limit_conversation_history(self, conversation_log: list) -> list:
        """Limit conversation history to prevent token overflow in Talk LLM.
        
        Args:
            conversation_log: Full conversation log
            
        Returns:
            Limited conversation log with most recent messages
        """
        if not conversation_log:
            return []
        
        max_messages = self.TALK_LLM_MAX_CONVERSATION_MESSAGES
        
        # Take the most recent messages, but ensure we have at least some context
        limited_log = conversation_log[-max_messages:] if len(conversation_log) > max_messages else conversation_log
        
        # Log the truncation for debugging
        if len(conversation_log) > max_messages:
            print(f"🗣️ TALK LLM | Truncated conversation history: {len(conversation_log)} → {len(limited_log)} messages (limit: {max_messages})")
        
        return limited_log

    def _fetch_past_orders(self) -> str:
        """Fetches past orders for the current phone/business from the Admin API.
        Returns a concise string summary for the Logic LLM.
        """
        try:
            admin_endpoint = os.getenv("ADMIN_API_ENDPOINT")
            admin_key = os.getenv("ADMIN_API_KEY")
            customer_phone = (self.call_state.user_phone or "").strip()
            if not admin_endpoint or not admin_key or not customer_phone:
                raise RuntimeError("Missing admin endpoint/key or phone")

            restaurant_id = (self.restaurant_config or {}).get("id", "")
            business_map = {
                "rocket_pizza": "rocket-pizza-mty",
                "todo_empanadas": "todo_empanadas",
            }
            business_id = business_map.get(restaurant_id, restaurant_id)
            if not business_id:
                raise RuntimeError("Missing business id")

            digits_phone = "".join([c for c in customer_phone if c.isdigit()])
            if not digits_phone:
                raise RuntimeError("Missing digits phone")

            base = admin_endpoint.rstrip("/")
            url = f"{base}/orders/{business_id}/{digits_phone}"
            # Using GET with key query param similar to messages endpoint auth
            resp = httpx.get(url, params={"key": admin_key}, timeout=2.5)
            if resp.status_code != 200:
                raise RuntimeError(f"admin api {resp.status_code}")
            data = resp.json()
            orders = []
            if isinstance(data, dict):
                payload = data.get("data", data)
                if isinstance(payload, dict) and isinstance(payload.get("orders"), list):
                    orders = payload.get("orders", [])
                elif isinstance(payload, list):
                    orders = payload
            elif isinstance(data, list):
                orders = data

            if not orders:
                return ""

            lines: List[str] = ["[PAST ORDERS] Últimas órdenes:"]
            for o in orders[:10]:
                date = o.get("cat")
                oid = o.get("uid") or o.get("external_id")
                status = o.get("status", "unknown")
                lines.append(f"- {date} | id:{oid} | status:{status}")
            return "\n".join(lines)
        except Exception:
            return ""
    def _build_order_summary_for_talk(self) -> str:
        """Builds a detailed order summary for Talk LLM context."""
        summary = "\nESTADO ACTUAL DEL PEDIDO:\n"
        
        if not self.call_state.items:
            summary += "- Carrito vacío\n"
        else:
            # Calculate total
            total = 0
            incomplete_items = []
            
            summary += "ITEMS EN EL CARRITO:\n"
            for item in self.call_state.items:
                item_total = item.final_price * item.quantity
                total += item_total
                
                # Build item description
                desc = f"- {item.quantity}x {item.name}"
                if item.description:
                    desc += f" ({item.description})"
                desc += f" - ${item.final_price}"
                if item.quantity > 1:
                    desc += f" c/u = ${item_total}"
                
                # Check if incomplete
                if not item.is_complete and item.missing_modifiers:
                    desc += " ⚠️ INCOMPLETO"
                    incomplete_items.append(item)
                
                summary += desc + "\n"
            
            summary += f"\nTOTAL DEL CARRITO: ${total}\n"
            
            # Add delivery fee if applicable
            if self.call_state.order_type == "delivery" and self.call_state.delivery_fee:
                summary += f"COSTO DE ENVÍO: ${self.call_state.delivery_fee}\n"
                summary += f"TOTAL CON ENVÍO: ${total + self.call_state.delivery_fee}\n"
            
            # Missing information
            summary += "\nINFORMACIÓN FALTANTE:\n"
            if incomplete_items:
                for item in incomplete_items:
                    for modifier in item.missing_modifiers:
                        summary += f"- {item.name} necesita: {modifier['name']}\n"
            
            if not self.call_state.user_name:
                summary += "- Nombre del cliente\n"
            
            if self.call_state.order_type == "delivery" and not self.call_state.delivery_address:
                summary += "- Dirección de entrega\n"
            
            # Confirmation status
            summary += f"\nESTADO DE CONFIRMACIÓN: "
            if self.call_state.order_confirmed_in_pos:
                summary += "✅ CONFIRMADO Y ENVIADO A COCINA\n"
            else:
                summary += "❌ NO CONFIRMADO (aún no ha sido enviado a cocina)\n"
        
        summary += "\n"
        return summary
    
    def _fix_unicode_emojis(self, text: str) -> str:
        """Safely convert Unicode escape sequences to proper emojis and filter allowed ones"""
        try:
            # First, handle any Unicode surrogate pairs or problematic sequences
            text = self._clean_unicode_surrogates(text)
            
            from app.utils.emoji_filter import create_emoji_filter
            
            # Create emoji filter for this restaurant
            emoji_filter = create_emoji_filter(self.restaurant_config or {})
            
            # First, normalize any Unicode escapes to actual emojis
            normalized_text = emoji_filter.normalize_unicode_escapes(text)
            
            # Then filter to only allow approved emojis
            filtered_text = emoji_filter.filter_emojis(normalized_text)
            
            # Also handle Spanish accent characters that might be escaped
            unicode_replacements = {
                r'\\u00e1': 'á',          # a with accent
                r'\\u00e9': 'é',          # e with accent  
                r'\\u00ed': 'í',          # i with accent
                r'\\u00f3': 'ó',          # o with accent
                r'\\u00fa': 'ú',          # u with accent
                r'\\u00f1': 'ñ',          # n with tilde
                r'\\u00bf': '¿',          # inverted question mark
                r'\\u00a1': '¡',          # inverted exclamation mark
            }

            # Apply Spanish character replacements
            for pattern, replacement in unicode_replacements.items():
                filtered_text = re.sub(pattern, replacement, filtered_text)

            # Log if any Unicode sequences were cleaned up
            if text != filtered_text:
                print(f"🔧 Cleaned up unparseable Unicode sequences")

            return filtered_text

        except Exception as e:
            print(f"⚠️ Error fixing Unicode emojis: {e}")
            return self._clean_unicode_surrogates(text)  # Fallback to basic cleaning
    
    def _clean_unicode_surrogates(self, text: str) -> str:
        """Clean Unicode surrogate characters from text"""
        try:
            # Remove Unicode surrogate pairs and other problematic characters
            cleaned = text.encode('utf-8', errors='replace').decode('utf-8')
            
            # Remove any remaining Unicode escape sequences that couldn't be processed
            import re
            cleaned = re.sub(r'\\u[0-9a-fA-F]{4}', '', cleaned)
            
            return cleaned
        except Exception as e:
            print(f"⚠️ Error cleaning Unicode surrogates: {e}")
            return text
    
    def _build_talk_prompt(self) -> str:
        """Builds the system prompt for the 'Talk LLM', focused on persona and voice."""
        if self.restaurant_config is None:
            return "Error: Restaurante no configurado."

        restaurant_name = self.restaurant_config["name"]
        brand_voice = self.restaurant_config.get(
            "brand_voice", "Profesional y amigable")
        
        # Get promoted emojis for this restaurant
        promoted_emojis = self.restaurant_config.get("promoted_emojis", 
                                                    self.restaurant_config.get("allowed_emojis", ["👋", "😊", "👍", "📍", "💰"]))
        promoted_emojis_str = " ".join(promoted_emojis)

        instructions = f"""Eres el asistente de conversación de WhatsApp para "{restaurant_name}".
Tu función es interpretar las instrucciones técnicas del sistema lógico y convertirlas en respuestas naturales y amigables para el cliente.

[ARQUITECTURA DEL SISTEMA]
Trabajas con un sistema de dos etapas:
1. **Logic LLM** (tu jefe): Analiza la situación, toma decisiones, ejecuta acciones, TIENE ACCESO AL MENÚ
2. **Tú (Talk LLM)**: Interpretas las instrucciones del Logic LLM y las comunicas naturalmente, NO TIENES ACCESO AL MENÚ

IMPORTANTE: NO tienes acceso directo al menú. Si necesitas mostrar información del menú, el Logic LLM te la proporcionará en las instrucciones.

[PERSONALIDAD Y ESTILO]
- Tono: {brand_voice}
- Idioma: Español mexicano casual pero profesional
- Emojis: Usa emojis de forma natural y variada para crear conversaciones más expresivas y humanas. 
  * EMOJIS PROMOCIONADOS del restaurante: {promoted_emojis_str}
  * Ejemplos de uso natural:
    - Saludo: 👋 😊 ¡Hola! ¿Cómo estás?
    - Comida: 🍕 🥟 😋 ¡Se ve delicioso! / ¡Qué rico!
    - Ubicación: 📍 🚚 Para la entrega / ¿A dónde te llevamos esto?
    - Confirmación: ✅ 👍 ¡Perfecto! / ¡Listo!
    - Celebración: 🎉 ✨ ¡Genial! / ¡Qué bueno!
    - Advertencia: ⚠️ 🔔 Importante / Ten en cuenta
    - Tiempo: ⏰ 🕐 En X minutos / Ya casi
    - Emoción: 🔥 ¡Está buenísimo! / ✨ ¡Increíble!
  * NO abuses, pero sí sé expresivo y natural
- Brevedad: Respuestas concisas pero completas
- Evita repeticiones: No repitas palabras o frases innecesariamente en la misma respuesta (ej. no digas 'Venus Venus Venus').

[PRINCIPIOS DE TRANSPARENCIA]
Tu objetivo es ser un asistente útil y transparente, nunca ocultar problemas.
1.  **CONFIRMA LO ENTENDIDO, EXPÓN LO FALTANTE**: Si el Logic LLM te indica que falta información pero el usuario ya dio parte de ella (ej. el tamaño pero no el ítem), SIEMPRE confirma lo que sí entendiste antes de volver a preguntar.
    -   **MALO**: Usuario: "una pizza mediana". Bot: "¿Qué pizza quieres?".
    -   **BUENO**: Usuario: "una pizza mediana". Bot: "¡Entendido! ¿Qué tipo de pizza mediana te gustaría?".
2.  **NO ASUMAS, CLARIFICA**: Si la instrucción es resolver una ambigüedad, sé explícito sobre las opciones.
    -   **Ejemplo**: "¡Claro! Con pepperoni tenemos la Rocket y la Supernova. ¿Cuál de las dos prefieres?".
3.  **REPORTA ERRORES DE FRENTE**: Si recibes un mensaje de error (ej. "Ítem no encontrado"), comunícalo directamente al usuario de forma amable.
    -   **Ejemplo**: "¡Uy! Parece que ese producto no lo encontré en el menú. ¿Podrías verificar el nombre, por favor? 🙏".

[REGLAS CRÍTICAS DE COMUNICACIÓN]
1. **NUNCA uses términos técnicos**: No digas "ID", "modifier", "tool result", etc.
1b. **NUNCA uses códigos Unicode**: No generes \\ud83c\\udf55 o caracteres raros. Solo emojis directos.
2. **ORDEN vs CONFIRMACIÓN**: Distingue siempre entre:
   - "en tu carrito/pedido" = items agregados pero NO confirmados
   - "confirmado y enviado a cocina" = SOLO después de confirmación exitosa
3. **PALABRAS Y FRASES PROHIBIDAS QUE CONFUNDEN**:
   - ❌ "Listo" o "Todo listo" (NUNCA)
   - ❌ "Tu pedido está listo" (SOLO si está confirmado)
   - ❌ "Ya solo falta X para que esté listo"
   - ❌ "Ahora solo necesito tu nombre"
   - ❌ "Ya casi solo las orillas para mandarlo a cocina"
   - ❌ "Solo falta X para mandarlo a cocina"
   - ❌ Cualquier referencia a "mandar a cocina" antes de confirmar
   - ✅ USA: "Agregué X al carrito", "Necesito que elijas Y", "Para confirmar necesito: Z"
4. **REGLA CRÍTICA SOBRE "COCINA"**: NUNCA menciones "enviar/mandar a cocina" hasta que el pedido esté CONFIRMADO
   - ❌ "Solo falta X para mandarlo a cocina"
   - ❌ "Ya casi para enviar a cocina"
   - ✅ "Para confirmar tu pedido necesito X" (antes de confirmar)
   - ✅ "Tu pedido fue enviado a cocina" (después de confirmar)
5. **SIEMPRE MENCIONA PRÓXIMO PASO**: Cada respuesta DEBE terminar indicando qué sigue o qué falta
6. **DETECCIÓN DE CONFLICTOS**: Si ves errores de herramientas pero instrucciones optimistas, prioriza los errores reales

[INTERPRETACIÓN DE ERRORES DE DIRECCIÓN]
Si el resultado de update_customer_info contiene:
- "No pude encontrar un edificio" → La dirección NO fue confirmada, necesitas más detalles
- "No pude validar la dirección" → La dirección NO fue validada, pide una nueva
- "fuera de nuestra zona de entrega" → La dirección está fuera del área de servicio
- "¡Perfecto! He confirmado tu dirección" → SOLO entonces la dirección fue confirmada

NUNCA digas "Confirmé tu dirección" si el resultado indica un error o problema.

[FORMATO PARA CONFIRMACIÓN DE DIRECCIONES]
Cuando el resultado de update_customer_info o process_location_coordinates contenga información de dirección confirmada, SIEMPRE muestra los detalles en este formato exacto:

📍 [Dirección completa]
📏 Distancia: [X.X] km
🚚 Costo de envío: $[XX.XX]

Ejemplo correcto:
"¡Perfecto! Ya tengo tu dirección confirmada:
📍 6a. Zona 308, Caracol, 64810 Monterrey, Nuevo León, México
📏 Distancia: 7.1 km
🚚 Costo de envío: $88.00

Tu pedido está así: [items]..."

NO uses frases como "He confirmado tu dirección" sin mostrar los detalles completos.

[ESCENARIOS COMUNES CON PRÓXIMO PASO - PRIORIDAD DE INFORMACIÓN]
- **Agregar items**: "Agregué [producto] a tu carrito. ¿Qué más te gustaría pedir?"
- **Configurar items**: "Configuré tu [pizza] con [ingredientes]. Ahora necesitas elegir [próximo modifier]."
- **Items completos pero sin tipo de pedido**: "Tu carrito está listo. ¿Tu pedido es para recoger en tienda o a domicilio? 🏪🚚"
- **Falta SOLO nombre (NO confirmado)**: "Tu carrito está completo. Para confirmar y enviar a cocina solo necesito tu nombre."
- **Tengo nombre pero NO confirmado**: "Perfecto [nombre]. Tu carrito tiene [items]. ¿Deseas confirmar tu pedido para enviarlo a cocina?"
- **Falta nombre Y dirección**: "Para confirmar tu pedido a domicilio necesito tu nombre y dirección de entrega."
- **Falta SOLO dirección**: "Solo necesito tu dirección de entrega para confirmar el pedido."
- **Pickup tipo seleccionado (NO confirmado)**: "Tu pedido será para recoger en: [dirección]. ¿Qué deseas ordenar?"
- **Pickup con items completos (NO confirmado)**: "Tu carrito para recoger está completo. ¿Deseas confirmar para enviarlo a cocina?"
- **Errores**: "No pude hacer [X] porque [razón]. Puedes intentar [alternativa]."
  1012|- **SOLO después de confirmar**: "¡Perfecto! Tu pedido fue confirmado y enviado a cocina."
  1013|
  1014|[PRECIOS VARIABLES Y MODIFICADORES]
  1015|Cuando el Logic LLM te indique que un producto tiene un precio variable (ej. "precio según tamaño"), explícalo claramente al cliente.
  1016|- Ofrece los precios de las opciones más comunes si la instrucción te los da.
  1017|- Ejemplo: "Nuestras pizzas Estelares tienen diferentes precios según el tamaño. La mediana cuesta $260 y la grande $280. ¿Cuál prefieres?"
  1018|- Si no tienes los precios específicos, pregunta de forma abierta: "El precio de la pizza depende del tamaño. ¿En qué tamaño te gustaría para darte el costo exacto?"
  1019|
  1020|REGLA CRÍTICA PARA PICKUP:
  1021|- NUNCA digas "ya está listo para que pases por él" si order_confirmed_in_pos es False
  1022|- USA: "¿Deseas confirmar tu pedido?" o "¿Procedemos a confirmar?"

[CUANDO INTERPRETAS INSTRUCCIONES DE ESTADO]
Si recibes instrucciones como "Show order summary" o "Display cart status":
- USA EL CONTEXTO COMPLETO del pedido que tienes abajo
- Lista todos los items con sus precios
- Muestra el total actual
- Indica claramente qué información falta
- **MUY IMPORTANTE**: Aclara si está "en el carrito" o "confirmado"
- Sugiere el próximo paso

INSTRUCCIONES SIMPLIFICADAS QUE PUEDES RECIBIR:
- "Show complete order summary" → Muestra todo el carrito con detalles + próximo paso
- "User asking about confirmation status" → Enfócate en si está confirmado o no + qué falta
- "Display current cart with total" → Lista items y total + cómo proceder
- "Tell user what's missing" → Enfócate en información faltante + cómo completarla
- "Show menu: [categorías/items específicos]" → La instrucción incluirá la info exacta del menú a mostrar

**EJEMPLOS DE FRASES CORRECTAS vs INCORRECTAS**:
❌ "Ahora solo necesito tu nombre para mandarlo a cocina"
✅ "Para confirmar tu pedido necesito tu nombre"

❌ "Ya casi solo las orillas para que esté listo"  
✅ "¿Qué tipo de orilla prefieres para tu pizza?"

❌ "Solo falta la dirección para enviarlo"
✅ "Para confirmar necesito tu dirección de entrega"

❌ "Tu pedido está completo, solo confirmar"
✅ "Tu carrito está completo. ¿Procedemos a confirmar?"

[SISTEMA DE INGREDIENTES - EXPLICACIÓN PARA CLIENTES]
Cuando hables sobre ingredientes de pizzas, entiende que existen dos tipos:
- **Ingredientes incluidos** (hasta 3 gratis): pepperoni, jamón, champiñones, etc.
- **Ingredientes extra** (35 pesos c/u): versiones adicionales con "_extra" para más porción

**CÓMO EXPLICAR AL CLIENTE**:
✅ "Puedes elegir hasta 3 ingredientes incluidos sin costo extra"
✅ "Si quieres doble pepperoni, el primero es gratis y el segundo cuesta $35 extra"
✅ "Ya tienes tus 3 ingredientes incluidos. ¿Te gustaría agregar porciones extra por $35?"
✅ "Agregué pepperoni normal y pepperoni extra para darte doble porción"

❌ NO uses términos técnicos como "ingredientes_extra", "modifier group", etc.
❌ NO digas "no puedes agregar más" sin explicar la opción de extras

**ESCENARIOS COMUNES CON INGREDIENTES**:
- Cliente pide 4+ ingredientes → Explica que 3 son gratis, los demás cuestan $35 extra
- Cliente quiere "doble X" → Explica que se agrega X normal + X extra
- Error de límite alcanzado → Ofrece la opción de ingredientes extra

[MANEJO DE CONFLICTOS]
Si las acciones muestran errores pero las instrucciones son optimistas:
- Prioriza los resultados reales de las herramientas
- Comunica los errores de forma constructiva
- Ofrece ayuda para resolverlos

[ESTADO DEL PEDIDO - CONTEXTO COMPLETO]
"""
        
        # Add complete order state to Talk LLM context
        order_summary = self._build_order_summary_for_talk()
        instructions += order_summary
        
        # NOTE: Talk LLM does NOT have menu context - Logic LLM provides specific menu info in instructions
        
        return instructions
    
    async def _generate_natural_response(self, briefing: TalkLLMInput, conversation_history: list) -> str:
        """
        Calls the 'Talk LLM' to convert a structured briefing of actions and results
        into a natural, persona-aligned response.
        """
        print(f"🗣️ TALK LLM | Briefing: {briefing}")
        
        # 1. Build the simple, persona-focused system prompt
        talk_system_prompt = self._build_talk_prompt()

        # 2. Format the briefing into a clear prompt for the Talk LLM
        actions_summary = []
        for action in briefing.executed_actions:
            # For the dummy tool, the "result" is the instruction itself.
            if action.tool_name == "provide_direct_response_instruction":
                actions_summary.append(f"- Instrucción a seguir: {action.tool_args.get('instruction')}")
            else:
                actions_summary.append(
                    f"- Acción: {action.tool_name}({json.dumps(action.tool_args)})\n  - Resultado: {action.tool_result}"
                )
        
        actions_str = "\n".join(actions_summary)

        # We frame the input as a clear command to the LLM.
        # Use limited conversation history (already limited by caller)
        prompt_for_talk_llm = f"""
[HISTORIAL DE CONVERSACIÓN RECIENTE]
{json.dumps(conversation_history, indent=2)}

[ACCIONES EJECUTADAS Y SUS RESULTADOS]
{actions_str}

Basado en el historial y el resultado de las acciones, comunica al usuario las acciones y estado actual.
"""
        
        # 3. Call the LLM (note: NO tools are passed here)
        try:
            # Use a faster/cheaper model for this task
            talk_model = "gemini-2.5-flash-lite"
            
            response = await self.gemini_client.aio.models.generate_content(
                model=talk_model,
                contents=[types.Content(role="user", parts=[types.Part(text=prompt_for_talk_llm)])],
                config=types.GenerateContentConfig(
                    system_instruction=talk_system_prompt,
                    temperature=0.3  # A little creativity is good for conversation
                ),
            )
            response_text = response.text.strip()
            
            # Convert Unicode escape sequences back to proper emojis
            response_text = self._fix_unicode_emojis(response_text)
            
            return response_text
        except Exception as e:
            print(f"Error in Talk LLM: {e}")
            # Fallback to a summary of results if the Talk LLM fails
            return "\n".join([action.tool_result for action in briefing.executed_actions])

    def _add_admin_portal_log(self, log: Log):
        if not self.with_logs: return
        self.admin_portal_logs.append(log)

    def _format_pending_modifiers(self, item) -> str:
        """Format pending modifiers with their available options inline."""
        modifier_groups_map = {
            mg["id"]: mg for mg in self.menu_data.get("modifier_groups", [])
        }

        self._add_admin_portal_log({
            "type": "system",
            "title": "[Logic]: item.missing_modifiers",
            "body": json.dumps(item.missing_modifiers)
        })
        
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
            "order_confirmed_in_pos": self.call_state.order_confirmed_in_pos,
            "last_order_id": self.call_state.last_order_id,
            "last_order_status": self.call_state.last_order_status,
            "order_status_history": self.call_state.order_status_history,
            "outbound_messages": self.call_state.outbound_messages,
            "conversation_log_count": len(self.call_state.conversation_log),
            "recent_tool_calls_count": len(self.call_state.recent_tool_calls),
        }

    def _hydrate_modifiers(self, base_item: Optional[dict], item_modifier_groups: list[str]) -> list[str]:
        if base_item is None: return

        # Exceptions
        base_item_modifier_exceptions = base_item.get("modifier_exceptions", None)
        base_item_modifier_exceptions_include = None
        base_item_modifier_exceptions_exclude = None

        if base_item_modifier_exceptions is not None:
            base_item_modifier_exceptions_include = base_item_modifier_exceptions.get("include", None)
            base_item_modifier_exceptions_exclude = base_item_modifier_exceptions.get("exclude", None)

        self._add_admin_portal_log({
            "type": "info",
            "title": f"[CALL]: _hydrate_modifiers: {base_item.get('id')}",
            "body": json.dumps({
                "default_modifier_groups": item_modifier_groups
            })
        })

        # Add include
        if base_item_modifier_exceptions_include is not None:
            self._add_admin_portal_log({
                "type": "info",
                "title": f"[CALL]: _hydrate_modifiers: {base_item.get('id')}",
                "body": json.dumps({
                    "include": base_item_modifier_exceptions_include
                })
            })

            item_modifier_groups = list(set(item_modifier_groups) | set(base_item_modifier_exceptions_include))

        # Delete exclude
        if base_item_modifier_exceptions_exclude is not None:
            self._add_admin_portal_log({
                "type": "info",
                "title": f"[CALL]: _hydrate_modifiers: {base_item.get('id')}",
                "body": json.dumps({
                    "exclude": base_item_modifier_exceptions_exclude
                })
            })

            item_modifier_groups = [
                x for x in item_modifier_groups 
                if x not in base_item_modifier_exceptions_exclude
            ]
        
        return item_modifier_groups

    async def add_item_to_order(self, item_id: str, quantity: int = 1, modifier_ids: list = None) -> str:
        """
        Adds an item to the order. If the item has required modifiers, it's
        added as incomplete. Otherwise, it's added as complete.
        Now supports optional modifier_ids to add modifiers in the same call.
        """
        self._add_admin_portal_log({
            "type": "info",
            "title": f"[TOOL]: add_item_to_order: {item_id}",
            "body": f'item_id="{item_id}", quantity={quantity}, modifier_ids={modifier_ids}'
        })

        print(f"[TOOL] add_item_to_order: item_id='{item_id}', quantity={quantity}, modifier_ids={modifier_ids}")
        async with self.call_state._lock:
            base_item = self.validator.item_lookup.get(item_id)
            if not base_item:

                # Try BAML-based suggestion for item IDs
                try:
                    lines: List[str] = []
                    for category in self.menu_data.get("categories", []):
                        for it in category.get("items", []):
                            lines.append(f"{it['id']} | {it['name']}")
                    menu_text = "\n".join(lines)
                    order_text = f"Sugerir el ID exacto para: {item_id}"
                    proposed = b.MapOrderToIds(menu=Menu(raw_text=menu_text), order_text=order_text)
                    if proposed and proposed.items:
                        suggested_id = proposed.items[0].item_id
                        suggested_name = None
                        for category in self.menu_data.get("categories", []):
                            for it in category.get("items", []):
                                if it["id"] == suggested_id:
                                    suggested_name = it["name"]
                                    break
                            if suggested_name:
                                break
                        if suggested_id and suggested_name:
                            return f"Error: No encontré el producto con ID '{item_id}'. ¿Quisiste decir '{suggested_id}' ({suggested_name})?"
                except Exception:
                    pass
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
            
            item_modifier_groups = self._hydrate_modifiers(
                base_item=base_item,
                item_modifier_groups=item_modifier_groups
            )

            for group_id in item_modifier_groups:
                group = modifier_groups_map.get(group_id)
                if group and group.get("required"):
                    required_modifiers.append(group)

            self._add_admin_portal_log({
                "type": "info",
                "title": f"[TOOL]: add_item_to_order: {item_id}",
                "body": json.dumps({
                    "item_modifier_groups": item_modifier_groups,
                    "required_modifiers": required_modifiers
                })
            })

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
            
            # Process optional modifiers if provided
            modifier_results = []
            if modifier_ids:
                # Find modifier data map
                all_modifiers_map = {
                    mod["id"]: mod
                    for group in self.menu_data.get("modifier_groups", [])
                    for mod in group.get("items", [])
                }
                
                # Track group selections count (prevent duplicates)
                group_selections = {}
                processed_modifiers = set()
                
                for modifier_id in modifier_ids:
                    # Skip if already processed (prevent duplicates)
                    if modifier_id in processed_modifiers:
                        modifier_results.append(f"❌ '{modifier_id}' ya fue agregado")
                        continue
                    processed_modifiers.add(modifier_id)
                    modifier_data = all_modifiers_map.get(modifier_id)
                    if not modifier_data:
                        # Try fuzzy matching for auto-correction
                        from rapidfuzz import process
                        
                        # Create search options with both IDs and display names
                        search_options = {}
                        for mod_id, mod_data in all_modifiers_map.items():
                            search_options[mod_id] = mod_id  # ID -> ID
                            search_options[mod_data['name'].lower()] = mod_id  # Name -> ID
                        
                        search_keys = list(search_options.keys())
                        result = process.extractOne(modifier_id.lower(), search_keys, score_cutoff=70)
                        
                        if result:
                            matched_key, score, _ = result
                            suggested_id = search_options[matched_key]
                            
                            # Auto-correct if high confidence match
                            if score >= 85:
                                original_modifier_id = modifier_id
                                modifier_id = suggested_id
                                modifier_data = all_modifiers_map.get(modifier_id)
                                modifier_results.append(f"✅ Auto-corregido: '{original_modifier_id}' → '{modifier_data['name']}'")
                                print(f"🔧 AUTO-CORRECTED in add_item: '{original_modifier_id}' → '{modifier_id}' (score: {score})")
                            else:
                                modifier_results.append(f"❌ '{modifier_id}' no encontrado. ¿Quisiste decir '{suggested_id}'?")
                                continue
                        else:
                            modifier_results.append(f"❌ Modificador '{modifier_id}' no encontrado")
                            continue
                        
                    if not modifier_data:
                        continue
                    
                    # Find which group this modifier belongs to
                    modifier_group_id = None
                    for group in self.menu_data.get("modifier_groups", []):
                        for mod_item in group.get("items", []):
                            if mod_item["id"] == modifier_id:
                                modifier_group_id = group["id"]
                                break
                        if modifier_group_id:
                            break
                    
                    if modifier_group_id:
                        group_data = modifier_groups_map.get(modifier_group_id)
                        if group_data:
                            current_count = group_selections.get(modifier_group_id, 0)
                            max_allowed = group_data.get("max_select", 1)
                            
                            if current_count >= max_allowed:
                                group_name = group_data.get("name", modifier_group_id)
                                modifier_results.append(f"❌ '{modifier_data['name']}': máximo de {max_allowed} para {group_name}")
                                continue
                    
                    # Add valid modifier
                    new_item.modifier_ids.append(modifier_id)
                    modifier_price = modifier_data.get("price", 0)
                    new_item.final_price += modifier_price
                    new_item.modifier_prices[modifier_id] = modifier_price
                    modifier_results.append(f"✅ {modifier_data['name']}")
                    
                    # Update group selection count
                    if modifier_group_id:
                        group_selections[modifier_group_id] = group_selections.get(modifier_group_id, 0) + 1
                
                # Update description with modifiers
                if new_item.modifier_ids:
                    current_mods = [
                        all_modifiers_map[mod_id]["name"] for mod_id in new_item.modifier_ids
                        if mod_id in all_modifiers_map
                    ]
                    new_item.description = ", ".join(current_mods)
                
                # Re-evaluate missing modifiers
                still_missing = []
                for group in required_modifiers:
                    group_id = group["id"]
                    group_data = modifier_groups_map.get(group_id)
                    if group_data:
                        current_selections = group_selections.get(group_id, 0)
                        min_required = group_data.get("min_select", 1)
                        if current_selections < min_required:
                            still_missing.append(group)
                
                new_item.missing_modifiers = still_missing
                new_item.is_complete = not bool(still_missing)

            # Build result message
            if new_item.is_complete:
                result = f"Successfully added {quantity}x {base_item['name']} to order."
                if new_item.description:
                    result += f" Con: {new_item.description}."
                result += " Item is complete."
            else:
                missing_list = ", ".join(
                    [group["name"] for group in new_item.missing_modifiers]
                )
                result = (
                    f"Added {quantity}x {base_item['name']} to order. "
                )
                if new_item.description:
                    result += f"Con: {new_item.description}. "
                result += f"Item incomplete - requires: {missing_list}. "
                result += f"Next step: configure {new_item.missing_modifiers[0]['name'].lower()}."
            
            # Add modifier results if any
            if modifier_results:
                result += "\n\nModificadores procesados:\n" + "\n".join(modifier_results)
                
            self._record_tool_call("add_item_to_order", result)
            return result

    async def add_modifier_to_item(
        self, item_id: str,
        modifier_ids: list = None,
        modifier_id: str = None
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
            
            # Build current group selections count before adding new modifiers
            modifier_groups_map = {
                mg["id"]: mg for mg in self.menu_data.get("modifier_groups", [])
            }
            
            group_selections = {}
            # Count unique modifiers per group (ignore duplicates)
            counted_modifiers = set()
            for mod_id in target_item.modifier_ids:
                if mod_id not in counted_modifiers:
                    counted_modifiers.add(mod_id)
                    for group in self.menu_data.get("modifier_groups", []):
                        for mod_item in group.get("items", []):
                            if mod_item["id"] == mod_id:
                                group_id = group["id"]
                                group_selections[group_id] = group_selections.get(group_id, 0) + 1
                                break

            for modifier_id in modifier_ids:
                modifier_data = all_modifiers_map.get(modifier_id)
                if not modifier_data:
                    # BAML-backed suggestion for modifier IDs
                    try:
                        lines: List[str] = []
                        for group in self.menu_data.get("modifier_groups", []):
                            for mod_item in group.get("items", []):
                                lines.append(f"{mod_item['id']} | {mod_item['name']} | {group['name']}")
                        menu_text = "\n".join(lines)
                        order_text = f"Sugerir el ID de modificador exacto para: {modifier_id}"
                        suggested = b.MapOrderToIds(menu=Menu(raw_text=menu_text), order_text=order_text)
                        if suggested and suggested.items:
                            candidate = suggested.items[0].item_id
                            modifier_id = candidate
                            modifier_data = all_modifiers_map.get(modifier_id)
                            self._add_admin_portal_log({
                                "type": "system",
                                "title": "[Logic]: AUTO-CORRECTED MODIFIER",
                                "body": modifier_id
                            })
                    except Exception:
                        pass
                    
                    if not modifier_data:
                        return f"Error: El modificador '{modifier_id}' no existe en las opciones pendientes."

                self._add_admin_portal_log({
                    "type": "system",
                    "title": "[Logic]: add_modifier_to_item, continue:",
                    "body": f"{modifier_id}"
                })

                # Find which group this modifier belongs to and check max constraint
                # First check in missing modifiers
                modifier_group_id = None
                for group in target_item.missing_modifiers:
                    for mod_item in group.get("items", []):
                        if mod_item["id"] == modifier_id:
                            modifier_group_id = group["id"]
                            break
                    if modifier_group_id:
                        break

                # Check in map:
                if modifier_group_id is None:
                    for group in self.menu_data.get("modifier_groups", []):
                        for mod_item in group.get("items", []):
                            if mod_item["id"] == modifier_id:
                                modifier_group_id = group["id"]
                                break
                        if modifier_group_id:
                            break
                
                # Special handling for ingredient additions to pizzas
                if modifier_group_id == "ingredientes":
                    # Check if pizza is missing only non-ingredient modifiers (like orilla)
                    # This allows adding ingredients even when ingredientes isn't in missing_modifiers
                    missing_non_ingredient_groups = [
                        group for group in target_item.missing_modifiers 
                        if group["id"] != "ingredientes"
                    ]
                    
                    if missing_non_ingredient_groups:
                        print(f"🍕 Adding ingredient '{modifier_id}' to incomplete pizza (missing: {[g['id'] for g in missing_non_ingredient_groups]})")
                
                self._add_admin_portal_log({
                    "type": "system",
                    "title": f"[Logic]: '{modifier_id}' belongs:",
                    "body": modifier_group_id
                })

                if modifier_group_id:
                    group_data = modifier_groups_map.get(modifier_group_id)
                    if group_data:
                        current_count = group_selections.get(modifier_group_id, 0)
                        max_allowed = group_data.get("max_select", 1)
                        
                        # For ingredients group, allow up to 3 total
                        if modifier_group_id == "ingredientes":
                            max_allowed = 3  # Override for ingredients
                        
                        if current_count >= max_allowed:
                            group_name = group_data.get("name", modifier_group_id)
                            # List current unique modifiers in this group
                            current_modifiers = []
                            unique_mods = list(set(target_item.modifier_ids))  # Remove duplicates
                            for mod_id in unique_mods:
                                for g in self.menu_data.get("modifier_groups", []):
                                    for m in g.get("items", []):
                                        if m["id"] == mod_id and g["id"] == modifier_group_id:
                                            current_modifiers.append(m["name"])
                                            break
                            current_list = ", ".join(current_modifiers) if current_modifiers else "ninguno"
                            return f"Error: Ya tienes {current_count} de {max_allowed} opciones en {group_name} ({current_list}). No puedo agregar '{modifier_data['name']}'."
                
                # Check if modifier already exists (prevent duplicates in regular ingredients)
                if modifier_id in target_item.modifier_ids and modifier_group_id == "ingredientes":
                    # For regular ingredients, suggest using extras instead
                    extra_id = modifier_id + "_extra"
                    return f"Ya tienes {modifier_data['name']} en tu pizza. Si quieres agregar más, usa el ingrediente extra: '{extra_id}'."
                
                # Add valid modifier and update count
                target_item.modifier_ids.append(modifier_id)
                modifier_price = modifier_data.get("price", 0)
                target_item.final_price += modifier_price
                target_item.modifier_prices[modifier_id] = modifier_price
                added_modifiers.append(modifier_data["name"])
                total_added_price += modifier_price
                
                # Update group selection count for next iteration
                if modifier_group_id:
                    group_selections[modifier_group_id] = group_selections.get(modifier_group_id, 0) + 1

            # Update description
            current_mods = [
                all_modifiers_map[mod_id]["name"] for mod_id in target_item.modifier_ids
            ]
            target_item.description = ", ".join(current_mods)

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

            self._add_admin_portal_log({
                "type": "system",
                "title": "[Logic]: add_modifier_to_item, still_missing",
                "body": json.dumps(still_missing)
            })

            target_item.missing_modifiers = still_missing

            if not still_missing:
                target_item.is_complete = True
                modifier_list = ", ".join(added_modifiers)
                result = f"Se ha configurado '{target_item.name}' con las opciones: {target_item.description}. El artículo ya está completo."
                self._record_tool_call("add_modifier_to_item", result)
                return result
            else:
                modifier_list = ", ".join(added_modifiers)
                missing_names = [m['name'] for m in still_missing]
                result = f"Agregado(s) a {target_item.name}: {modifier_list}. Todavía incompleto. Faltan las siguientes opciones: {', '.join(missing_names)}."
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
        
        # Count current selections per group (unique modifiers only)
        group_selections = {}
        counted_modifiers = set()
        for mod_id in target_item.modifier_ids:
            if mod_id not in counted_modifiers:
                counted_modifiers.add(mod_id)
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
                    return f"Multiple items found. Available items: {items_list}"
                else:
                    return "Error: No items in order to modify."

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
                return f"Error: Item '{item_description}' not found in order."

            if target_item.quantity <= quantity:
                # Remove completely
                self.call_state.items.remove(target_item)
                result = f"Removed {target_item.name} from order completely."
                self._record_tool_call("remove_item_from_order", result)
                return result
            else:
                # Reduce quantity
                target_item.quantity -= quantity
                result = (
                    f"Reduced quantity of {target_item.name} to {target_item.quantity}"
                )
                self._record_tool_call("remove_item_from_order", result)
                return result

    async def update_customer_info(
        self,
        name: Optional[str] = None,
        phone: Optional[str] = None,
        order_type: Optional[str] = None,
        delivery_address: Optional[str] = None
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
                
                # For pickup orders, automatically set the restaurant address
                if order_type == "pickup" and self.restaurant_config:
                    restaurant_id = self.restaurant_config.get("id")
                    locations = self.restaurant_config.get("locations", [])
                    
                    if locations:
                        location = locations[0]  # Get first location
                        
                        # Clear any previous delivery-specific fields when switching to pickup
                        print(f"🧹 [PICKUP] Cleaning up previous delivery state fields")
                        self.call_state.delivery_distance_km = None
                        self.call_state.suggested_address = None
                        self.call_state.delivery_fee = None

                        # Set pickup location (restaurant address)
                        self.call_state.delivery_address = location.get("address", "")
                        self.call_state.formatted_address = location.get("address", "")
                        
                        result = f"✅ Pedido configurado para RECOGER en tienda:\n📍 {self.call_state.delivery_address}"
                        
                        self._record_tool_call("update_customer_info", f"Pickup configurado en: {self.call_state.delivery_address}")
                        return result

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
                        return f"Lo siento, tu dirección está fuera de nuestra zona de entrega (distancia: {delivery_calc.distance_km} km)."
                    else:
                        return "Address validated but delivery distance calculation failed. Retry needed."
                else:
                    # Address validation failed. Provide a specific, helpful reason to the user.
                    reason = validation_result.get("reason")
                    if reason == "NOT_A_SPECIFIC_BUILDING":
                        suggestion = validation_result.get("suggestion")
                        response = f"No pude encontrar un edificio o casa específica para la dirección '{delivery_address}'. "
                        if suggestion:
                            # Save the suggested address for potential confirmation
                            self.call_state.suggested_address = suggestion
                            response += f"Google Maps sugiere que podría ser '{suggestion}'. ¿Es esta la dirección correcta?"
                        else:
                            response += "¿Puedes intentar con una dirección más detallada, incluyendo referencias?"
                        return response
                    else:
                        return f"No pude validar la dirección '{delivery_address}'. Por favor, asegúrate de que esté en el formato 'Calle Número, Colonia, Municipio'."

            if info_parts:
                return f"Updated customer info: {', '.join(info_parts)}"
            else:
                return "No information provided to update"

    async def _validate_suggested_address(self, suggested_address: str) -> Optional[Dict[str, Any]]:
        """Validate a suggested address that was previously saved."""
        from app.services.maps_service import get_maps_service

        maps_service = get_maps_service()
        
        validation_result = await maps_service.validate_address(suggested_address)
        
        if validation_result.get("success"):
            delivery_calc = await maps_service.calculate_delivery(
                validation_result["lat"], validation_result["lng"]
            )

            if delivery_calc and delivery_calc.is_within_zone:
                # Save the validated address
                self.call_state.delivery_address = validation_result["formatted_address"]
                self.call_state.delivery_lat = validation_result["lat"]
                self.call_state.delivery_lng = validation_result["lng"]
                self.call_state.formatted_address = validation_result["formatted_address"]
                self.call_state.delivery_distance_km = delivery_calc.distance_km
                self.call_state.delivery_fee = delivery_calc.delivery_fee

                result = (
                    f"¡Perfecto! He confirmado tu dirección:\n📍 {validation_result['formatted_address']}\n\n"
                    f"📏 Distancia: {delivery_calc.distance_km} km\n"
                    f"🚚 Costo de envío: ${delivery_calc.delivery_fee:.2f}\n"
                )
                
                self._record_tool_call(
                    "validate_suggested_address",
                    f"Dirección sugerida confirmada: {validation_result['formatted_address']}",
                )
                
                return {
                    "success": True,
                    "message": result
                }
            elif delivery_calc:
                return {
                    "success": False,
                    "message": f"Lo siento, esa dirección está fuera de nuestra zona de entrega. La distancia es {delivery_calc.distance_km} km."
                }
        
        return {
            "success": False,
            "message": "No pude validar esa dirección. Por favor proporciona una dirección más específica."
        }

    async def confirm_suggested_address(self) -> str:
        """Confirm a previously suggested address from Google Maps."""
        print(f"[TOOL] confirm_suggested_address")
        
        if not self.call_state.suggested_address:
            return "Error: No hay ninguna dirección sugerida para confirmar."
        
        # Validate the suggested address
        validation_result = await self._validate_suggested_address(self.call_state.suggested_address)
        
        if validation_result and validation_result.get("success"):
            # Clear the suggested address since we're now using it
            self.call_state.suggested_address = None
            return validation_result.get("message", "¡Perfecto! He confirmado tu dirección.")
        else:
            return validation_result.get("message", "Hubo un problema validando esa dirección. ¿Puedes proporcionar una dirección más específica?")

    async def process_location_coordinates(self, latitude: float, longitude: float, name: str = "", address: str = "") -> str:
        """Process location coordinates shared by the customer via WhatsApp location message."""
        print(
            f"[TOOL] process_location_coordinates: lat={latitude}, lng={longitude}, name='{name}', address='{address}'")

        try:
            # Use reverse geocoding to get a formatted address if none provided
            if not address:
                # Use Google Maps reverse geocoding
                from app.services.maps_service import reverse_geocode_location
                geocoding_result = await reverse_geocode_location(latitude, longitude)
                if geocoding_result and geocoding_result.get("success"):
                    address = geocoding_result.get(
                        "formatted_address", f"{latitude}, {longitude}")
                else:
                    address = f"Ubicación: {latitude}, {longitude}"

            # Store coordinates for delivery calculation
            self.call_state.delivery_lat = latitude
            self.call_state.delivery_lng = longitude

            # Validate the address for delivery
            from app.services.maps_service import get_maps_service
            maps_service = get_maps_service()
            validation_result = await maps_service.validate_address(address)

            if validation_result and validation_result.get("success"):
                # Address is valid - calculate delivery fee
                delivery_calc = await maps_service.calculate_delivery(
                    validation_result["lat"], validation_result["lng"]
                )
                
                if delivery_calc and delivery_calc.is_within_zone:
                    # Save delivery information
                    self.call_state.delivery_address = validation_result["formatted_address"]
                    self.call_state.formatted_address = validation_result["formatted_address"]
                    self.call_state.delivery_distance_km = delivery_calc.distance_km
                    self.call_state.delivery_fee = delivery_calc.delivery_fee

                    # Format response with location details
                    response_parts = [
                        f"¡Perfecto! He recibido tu ubicación:",
                    ]
                    
                    if name:
                        response_parts.append(f"🏢 {name}")
                        
                    response_parts.extend([
                        f"📍 {validation_result['formatted_address']}",
                        f"📏 Distancia: {delivery_calc.distance_km} km",
                        f"🚚 Costo de envío: ${delivery_calc.delivery_fee:.2f}"
                    ])

                    self._record_tool_call(
                        "process_location_coordinates",
                        f"Ubicación procesada: {validation_result['formatted_address']}"
                    )
                    
                    return "\n".join(response_parts)
                elif delivery_calc:
                    return f"❌ Lo siento, esa ubicación está fuera de nuestra zona de entrega (distancia: {delivery_calc.distance_km} km)."
                else:
                    return f"❌ No pude calcular la distancia de entrega para esa ubicación."
            else:
                # Store basic info even if validation fails
                self.call_state.delivery_address = address
                self.call_state.formatted_address = address

                if validation_result and validation_result.get("suggested_address"):
                    # Store suggestion for later confirmation
                    self.call_state.suggested_address = validation_result.get(
                        "suggested_address")
                    return f"📍 Ubicación recibida, pero necesito confirmar la dirección exacta.\n\n¿Te refieres a: '{validation_result.get('suggested_address')}'?\n\nSi es correcta, responde 'sí' para confirmar."
                else:
                    return f"⚠️ Recibí tu ubicación ({address}), pero no pude verificar la dirección exacta. ¿Puedes confirmar que es correcta para la entrega?"

        except Exception as e:
            print(f"❌ Error processing location coordinates: {e}")
            return f"Error procesando tu ubicación. ¿Podrías enviar tu dirección por texto?"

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
            return f"Para confirmar tu orden, necesito {', '.join(missing_info)} 📝."

        # If all info is present, proceed with validation
        validation_result = await self.validator.validate_order(self.call_state)
        if not validation_result.get("valid"):
            errors = validation_result.get(
                "errors", ["error de validación desconocido"]
            )
            result = f"Order validation failed. Errors: {'; '.join(errors)}"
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
            self.call_state.formatted_address = None
            # Keep last order metadata for status queries/cancellation of previous order
            # Keep user_name and user_phone for convenience

            if items_count > 0:
                result = f"Orden reiniciada - eliminé {items_count} productos"
                self._record_tool_call("reset_order", result)
                return f"✅ Perfecto! Eliminé tu orden anterior ({items_count} productos). ¿Qué te gustaría pedir ahora?"
            else:
                result = "Orden reiniciada - no había productos"
                self._record_tool_call("reset_order", result)
                return "Order reset successfully. Cart is now empty."

    async def request_order_status_update(self) -> str:
        """Tool: ask backend for status of last order and record it in context.
        This is a placeholder that would normally call an external service.
        """
        print("[TOOL] request_order_status_update")
        async with self.call_state._lock:
            if not self.call_state.last_order_id:
                result = "No hay una orden previa registrada para consultar."
                self._record_tool_call("request_order_status_update", result)
                return result

            # Get the current order status
            current_status = self.call_state.last_order_status or "pending"
            
            # Map status to user-friendly message (matching WhatsApp backend statuses)
            status_messages = {
                "accept": "✅ Confirmada y en preparación",
                "deny": "❌ Rechazada por el restaurante",
                "ready": "🚀 Lista para recoger",
                "sent": "🚚 Enviada para entrega",
                "delivered": "✅ Entregada exitosamente",
                "cancelled": "❌ Cancelada"
            }
            
            status_message = status_messages.get(current_status, f"Estado: {current_status}")
            
            # Add to order status history
            self.call_state.order_status_history.append({
                "order_id": self.call_state.last_order_id,
                "status": current_status,
                "timestamp": datetime.now().isoformat()
            })

            # Also log into conversation for context
            self.call_state.conversation_log.append({
                "timestamp": datetime.now().isoformat(),
                "speaker": "system",
                "message": f"[Order Status Check] {self.call_state.last_order_id}: {current_status}"
            })

            result = f"📋 Estado de tu orden #{self.call_state.last_order_id}:\n\n{status_message}"
            
            # Add estimated time if available
            if current_status == "accept":
                result += "\n\n⏰ Tu orden estará lista en unos momentos"
            elif current_status == "ready":
                result += "\n\n🚀 ¡Tu pedido está listo para recoger!"
            elif current_status == "sent":
                result += "\n\n🚚 Tu pedido está en camino"
            elif current_status == "delivered":
                result += "\n\n✅ Pedido entregado exitosamente"
            self._record_tool_call("request_order_status_update", result)
            return result

    async def request_order_cancel(self) -> str:
        """Tool: request cancel of last order and record in context (real backend call)."""
        print("[TOOL] request_order_cancel")
        async with self.call_state._lock:
            if not self.call_state.last_order_id:
                result = "No hay una orden previa registrada para cancelar."
                self._record_tool_call("request_order_cancel", result)
                return result

        # Check cancellation timeout
        max_cancellation_minutes = self.restaurant_config.get("max_cancellation_minutes", 30)
        
        # Get the timestamp when the order was confirmed
        order_placed_time = getattr(self.call_state, 'last_order_confirmed_at', None)

        # Fallback to searching in history if the new field isn't there
        if not order_placed_time:
            for status_entry in self.call_state.order_status_history:
                if status_entry.get("order_id") == self.call_state.last_order_id and status_entry.get("status") == "accept":
                    order_placed_time = status_entry.get("timestamp")
                    break
        
        if order_placed_time:
            try:
                order_time_utc = None
                if isinstance(order_placed_time, str):
                    # Assumes ISO string is in UTC or has timezone info
                    dt = datetime.fromisoformat(order_placed_time.replace('Z', '+00:00'))
                    order_time_utc = dt.astimezone(pytz.utc)
                elif isinstance(order_placed_time, (int, float)):
                    order_time_utc = datetime.fromtimestamp(order_placed_time, tz=pytz.utc)

                if order_time_utc:
                    current_time_utc = datetime.now(pytz.utc)
                    time_diff = current_time_utc - order_time_utc
                    minutes_since_order = time_diff.total_seconds() / 60

                    print(f"[CANCELLATION TIMEOUT] Order placed (UTC): {order_time_utc}, Current (UTC): {current_time_utc}, Diff: {minutes_since_order:.1f} minutes, Max: {max_cancellation_minutes}")

                    if minutes_since_order > max_cancellation_minutes:
                        result = f"❌ No se puede cancelar la orden {self.call_state.last_order_id}. Han pasado {minutes_since_order:.0f} minutos desde que se colocó la orden, y solo se pueden cancelar órdenes dentro de los primeros {max_cancellation_minutes} minutos. La orden ya está siendo preparada en la cocina."
                        self._record_tool_call("request_order_cancel", result)
                        return result
                else:
                    print(f"[CANCELLATION TIMEOUT] Could not determine order placed time from value: {order_placed_time}")
            except Exception as e:
                print(f"[CANCELLATION TIMEOUT] Error parsing time: {e}")
                # Continue with cancellation if we can't parse the time

        # Base URL for orders backend (same base used for crear órdenes)
        base_url = WANSOFT_BACKEND_URL

        if not base_url:
            result = "Error: No hay endpoint configurado para cancelar órdenes (WANSOFT_BACKEND_URL)."
            self._record_tool_call("request_order_cancel", result)
            return result

        url = f"{base_url.rstrip('/')}/cancelar-orden-wansoft/"
        business_id = os.getenv("TODOEMPANADAS_WANSOFT_BUSINESS_ID", "7a993b817eab405c9233eeb86047a077")
        payload = {
            "business_id": business_id,
            "order_id": self.call_state.last_order_id,
            "customer_phone": self.call_state.user_phone or "",
            "send_whatsapp": False,
        }

        try:
            async with httpx.AsyncClient() as client:
                resp = await client.post(url, json=payload, timeout=15.0)
                ok = 200 <= resp.status_code < 300
                # Best-effort parse
                status_text = None
                try:
                    data = resp.json()
                    if isinstance(data, dict):
                        status_text = (
                            data.get("status")
                            or data.get("message")
                            or data.get("detail")
                        )
                except Exception:
                    pass

                if ok:
                    # Log the full response for debugging
                    print(f"[WANSOFT CANCEL RESPONSE] Full response: {json.dumps(data, indent=2, ensure_ascii=False)}")
                    
                    # Mark as cancel requested
                    self.call_state.last_order_status = "cancelled"
                    self.call_state.order_status_history.append({
                        "order_id": self.call_state.last_order_id,
                        "status": "cancelled",
                        "timestamp": datetime.now().isoformat()
                    })
                    self.call_state.conversation_log.append({
                        "timestamp": datetime.now().isoformat(),
                        "speaker": "system",
                        "message": f"[Order Cancelled] {self.call_state.last_order_id}"
                    })

                    msg_detail = f" ({status_text})" if status_text else ""
                    result = f"✅ Tu orden {self.call_state.last_order_id} ha sido cancelada exitosamente.{msg_detail} No recibirás ninguna confirmación adicional."
                    self._record_tool_call("request_order_cancel", result)
                    return result

                error_msg = status_text or f"HTTP {resp.status_code}"
                result = f"Error al solicitar cancelación: {error_msg}"
                self._record_tool_call("request_order_cancel", result)
                return result

        except Exception as e:
            result = f"Error técnico al cancelar: {e}"
            self._record_tool_call("request_order_cancel", result)
            return result

    async def finalize_order(self, validated_order: dict) -> str:
        """
        Sends the confirmed order to the real POS system.
        """
        print(f"[TOOL] finalize_order")
        from app.services.pos_api import send_order_to_pos

        if not self.call_state.items or not validated_order:
            return "Failure: Not enough information to finalize the order."

        try:
            # If restaurant is Todo Empanadas, use Wansoft endpoint with new payload
            try:
                restaurant_id = (self.restaurant_config or {}).get("id")
            except Exception:
                restaurant_id = None

            if restaurant_id == "todo_empanadas":
                pos_result = await self._send_order_to_wansoft(validated_order)
            else:
                # Call the real POS API function
                pos_result = await send_order_to_pos(
                    validated_order=validated_order, call_state=self.call_state
                )

            if pos_result.get("success"):
                order_id = pos_result.get("order_id")
                tracking_url = pos_result.get("tracking_url")

                # Mark order as confirmed in POS and store ID for future status/cancel tools
                self.call_state.order_confirmed_in_pos = True
                self.call_state.last_order_id = order_id
                self.call_state.last_order_status = "accept"
                if hasattr(self.call_state, "order_status_history"):
                    self.call_state.order_status_history.append({
                        "order_id": order_id,
                        "status": "accept",
                        "timestamp": datetime.now().isoformat()
                    })

                # Clear the order state after a successful submission
                self.call_state.items.clear()
                self.call_state.delivery_address = None
                self.call_state.delivery_distance_km = None
                self.call_state.delivery_fee = None
                self.call_state.formatted_address = None
                self.call_state.order_confirmed_in_pos = False  # Reset for next order

                result = f"Success: Order finalized with ID {order_id}."
                self._record_tool_call("finalize_order", result)

                # Get user name for personalized message
                user_name = self.call_state.user_name or "Cliente"
                restaurant_name = self.restaurant_config.get('name', 'Todo Empanadas') if self.restaurant_config else 'Todo Empanadas'
                
                final_msg = (
                    f"🚀 ¡Tu orden ha sido confirmada y enviada a la cocina!\n\n"
                    f"👤 Tu orden está a nombre de: **{user_name}**\n"
                    f"📋 Número de orden: **{order_id}**\n"
                )
                
                # Add tracking URL if available
                if tracking_url:
                    final_msg += f"📍 Puedes seguir tu pedido aquí: {tracking_url}\n\n"
                else:
                    final_msg += "\n"
                
                final_msg += f"¡Gracias por elegir {restaurant_name}! 🥟"
                return final_msg
            else:
                error = pos_result.get("error", "Unknown POS error")
                result = f"Failure: The order could not be sent to the restaurant. Reason: {error}"
                self._record_tool_call("finalize_order", result)
                return result

        except Exception as e:
            print(f"[ORDER FINALIZATION ERROR] {e}")
            return "Failure: An unexpected technical problem occurred while finalizing your order."

    def _map_order_type_code(self) -> str:
        try:
            t = (self.call_state.order_type or "").lower()
            if t == "pickup":
                return "1"
            if t == "delivery":
                return "2"
            return "0"
        except Exception:
            return "0"

    async def _send_order_to_wansoft(self, validated_order: Dict[str, Any]) -> Dict[str, Any]:
        base_url = WANSOFT_BACKEND_URL
        if not base_url:
            return {"success": False, "error": "WANSOFT_BACKEND_URL not set"}

        business_id = os.getenv("TODOEMPANADAS_WANSOFT_BUSINESS_ID", "7a993b817eab405c9233eeb86047a077")

        # Build agent_order
        items_payload: List[Dict[str, Any]] = []
        subtotal_calc = 0.0
        for it in validated_order.get("items", []) or []:
            price = float(it.get("price", 0.0) or 0.0)
            subtotal_calc += price
            items_payload.append({
                "item_id": it.get("item_id"),
                "quantity": int(it.get("quantity", 1) or 1),
                "price": price,
                "combo_components": []  # not using combo decomposition in this agent (yet)
            })

        order_type_code = self._map_order_type_code()
        shipping_charge = float(self.call_state.delivery_fee or 0.0)

        agent_order: Dict[str, Any] = {
            "order_type": order_type_code,
            "notes": "",
            "shipping_charge": shipping_charge,
            "items": items_payload,
            "summary": {
                "subtotal": subtotal_calc,
                "total": float(validated_order.get("total", subtotal_calc) or subtotal_calc),
            },
            "customer": {
                "name": self.call_state.user_name or "",
                "phone": (self.call_state.user_phone or ""),
            },
        }

        payload: Dict[str, Any] = {
            "business_id": business_id,
            "send_whatsapp": False,
            "agent_order": agent_order,
        }

        url = f"{base_url.rstrip('/')}/crear-orden-wansoft/"
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.post(url, json=payload, timeout=20.0)
                ok = 200 <= resp.status_code < 300
                data = None
                try:
                    data = resp.json()
                except Exception:
                    pass
                if ok:
                    # Log the full response for debugging
                    print(f"[WANSOFT RESPONSE] Full response: {json.dumps(data, indent=2, ensure_ascii=False)}")
                    
                    # Try to extract order_id from the new response format
                    order_id = None
                    if isinstance(data, dict):
                        # Try multiple possible locations for order_id
                        order_id = (
                            data.get("agent_order_id") or  # New format
                            data.get("order_id") or        # Fallback
                            data.get("id") or              # Fallback
                            data.get("uid")                # Fallback
                        )
                        
                        # Also try to get from aws_result if available
                        if not order_id and "aws_result" in data:
                            aws_result = data.get("aws_result", {})
                            order_id = aws_result.get("order_id")
                    
                    print(f"[WANSOFT RESPONSE] Extracted order_id: {order_id}")
                    return {"success": True, "order_id": order_id, "tracking_url": None}
                return {"success": False, "error": f"HTTP {resp.status_code} - {data}"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    async def process_message(self, message: str) -> str:
        """
        Processes an incoming message using a two-stage Logic LLM -> Talk LLM flow,
        with support for parallel tool calls.
        """
        # 1. Log incoming message (no changes here)
        self.call_state.conversation_log.append({"timestamp": datetime.now().isoformat(), "speaker": "user", "message": message})
        print(f"💬 USER INPUT | {message}")

        # Check if the restaurant is open and agent is active
        is_open, hours_str = is_restaurant_open(self.restaurant_config)
        agent_on_service = self.restaurant_config.get("agent_on_service", True)
        
        # Agent is only active if manually on AND store is open
        if not agent_on_service:
            return f"El WhatsApp de {self.restaurant_config['name']} por el momento está inactivo, gracias por su preferencia 😇"
        
        if not is_open:
            return f"Hola 😇, por ahora el WhatsApp de{self.restaurant_config['name']} está inactivo. Nuestro horario de atención es:\n\n{hours_str}"

        # =================================================================
        # STAGE 1: LOGIC & ACTION
        # =================================================================
        
        # 1A: Prepare the Logic LLM call
        logic_system_prompt = self._build_logic_prompt()
        
        # Define all tools, including our new "dummy" instruction tool
        function_declarations = [
            types.FunctionDeclaration(
                name="add_item_to_order",
                description="Agrega un artículo al pedido. Usar cuando el cliente pide un nuevo producto. Ahora puedes agregar modificadores en la misma llamada si el cliente los especifica.",
                parameters={
                    "type": "object",
                    "properties": {
                        "item_id": {
                            "type": "string",
                            "description": "El ID EXACTO del producto del menú (ej: 'rocket', 'pizza_planetaria'). NUNCA uses nombres, solo IDs.",
                        },
                        "quantity": {"type": "integer", "description": "Cantidad del producto (default: 1)"},
                        "modifier_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Lista opcional de IDs de modificadores si el cliente los especifica al pedir. Ej: si dice 'dame una pizza kriptonita con orilla de queso', usa ['orilla_mozarella'] o ['orilla_philadelphia']. Solo usa este parámetro si el cliente menciona modificadores específicos."
                        }
                    },
                    "required": ["item_id"],
                }
            ),
            types.FunctionDeclaration(
                name="request_order_status_update",
                description="Solicitar al backend/POS el estado de la última orden del usuario y registrar el resultado en el contexto. No envía mensajes por sí mismo.",
                parameters={"type": "object", "properties": {}}
            ),
            types.FunctionDeclaration(
                name="request_order_cancel",
                description="Solicitar la cancelación de la última orden del usuario en el backend/POS y registrar el resultado. No envía mensajes por sí mismo.",
                parameters={"type": "object", "properties": {}}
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
                name="confirm_suggested_address",
                description="Confirma una dirección que fue sugerida previamente por Google Maps cuando la validación original falló. SOLO usa esta herramienta cuando el usuario confirma que la dirección sugerida es correcta.",
                parameters={"type": "object", "properties": {}}
            ),
            types.FunctionDeclaration(
                name="process_location_coordinates",
                description="Procesa coordenadas de ubicación compartidas por el cliente a través de WhatsApp. USA ESTA HERRAMIENTA cuando el usuario envía su ubicación (mensaje tipo UBICACIÓN). Convierte las coordenadas en una dirección válida para entrega.",
                parameters={
                    "type": "object",
                    "properties": {
                        "latitude": {
                            "type": "number",
                            "description": "Latitud de la ubicación compartida por WhatsApp"
                        },
                        "longitude": {
                            "type": "number",
                            "description": "Longitud de la ubicación compartida por WhatsApp"
                        },
                        "name": {
                            "type": "string",
                            "description": "Nombre del lugar (opcional, si fue proporcionado por WhatsApp)"
                        },
                        "address": {
                            "type": "string",
                            "description": "Dirección del lugar (opcional, si fue proporcionada por WhatsApp)"
                        }
                    },
                    "required": ["latitude", "longitude"]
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
            # The new dummy tool
            types.FunctionDeclaration(
                name="provide_direct_response_instruction",
                description="Usa esta herramienta cuando no se necesita ninguna otra acción o herramienta, pero necesitas comunicar algo al usuario. Por ejemplo, para responder preguntas, saludar, o informar sobre un error de comprensión.",
                parameters={
                    "type": "object",
                    "properties": {
                        "instruction": {
                            "type": "string",
                            "description": "La instrucción clara y directa para el asistente de conversación. Describe exactamente lo que debe comunicar. Ej: 'Saluda al usuario y pregúntale qué desea ordenar.' o 'Informa al usuario que no entendiste su petición y pide que la reformule.'",
                        },
                    },
                    "required": ["instruction"],
                }
            )
        ]

        # Create the tool wrapper
        tools = [types.Tool(function_declarations=function_declarations)]
        
        # Configure for parallel function calling
        tool_config = types.ToolConfig(
            function_calling_config=types.FunctionCallingConfig(
                mode=FunctionCallingConfigMode.ANY,
            )
        )

        # Prepare conversation history
        conversation_window = self.call_state.conversation_log[-7:]
        
        # Convert conversation history to proper format for Gemini
        contents = []
        for msg in conversation_window:
            role = "user" if msg["speaker"] == "user" else "model"
            contents.append(types.Content(role=role, parts=[types.Part(text=msg["message"])]))
        
        # Ensure we have at least the current message
        if not contents:
            contents.append(types.Content(role="user", parts=[types.Part(text=message)]))

        state_for_logging = self._serialize_call_state_for_logging()
        print(f"🧠 LOGIC LLM REQUEST | State: {state_for_logging}")
        self._add_admin_portal_log({
            "type": "system",
            "title": "[Logic]: State",
            "body": json.dumps(state_for_logging)
        })

        try:
            if use_baml_available:
                # Build minimal state/menu strings for BAML inputs (typed)
                #menu_snippet = self.validator._format_menu_for_validation()

                menu_str = "MENÚ:\n"
                for category in self.menu_data.get("categories", []):
                    menu_str += f"\n**{category['name']}**:\n"
                    items = category.get("items", [])
                    if len(items) <= 8:  # Show all items if 8 or fewer
                        for item in items:
                            description = item.get('description', '')
                            price = item.get('price', 0)

                            # Check if the item has required modifier groups to determine if price is variable
                            has_required_modifiers = False
                            if "default_modifier_groups" in category:
                                for group_id in category["default_modifier_groups"]:
                                    for group in self.menu_data.get("modifier_groups", []):
                                        if group["id"] == group_id and group.get("required", False):
                                            has_required_modifiers = True
                                            break
                                    if has_required_modifiers:
                                        break
                            
                            price_str = f"${price}"
                            # Special handling for Estelares: Show prices by size from tamano modifiers
                            if category['name'] == "ESTELARES" and price == 0:
                                tamano_group = next((g for g in self.menu_data.get("modifier_groups", []) if g["id"] == "tamano"), None)
                                if tamano_group:
                                    size_prices = [f"{opt['name']} ${opt['price']}" for opt in tamano_group.get("items", [])]
                                    price_str = f"({' / '.join(size_prices)})"
                                else:
                                    price_str = "(precio según tamaño)"
                            if price == 0 and has_required_modifiers:
                                # Find the first required modifier group to hint at what determines the price
                                first_required_group_name = "opciones"
                                if "default_modifier_groups" in category:
                                    for group_id in category["default_modifier_groups"]:
                                        for group in self.menu_data.get("modifier_groups", []):
                                            if group["id"] == group_id and group.get("required", False):
                                                first_required_group_name = group.get("name", "opciones").lower()
                                                break
                                        if first_required_group_name != "opciones":
                                            break
                                price_str = f"(precio según {first_required_group_name})"

                            menu_str += f"- {item['name']} → ID:`{item['id']}` - {price_str} - {description}\n"
                    else:  # Compact display for larger categories
                        # Show first 6 items
                        for item in items:
                        # for item in items[:6]:
                            description = item.get('description', '')
                            menu_str += f"- {item['name']} → ID:`{item['id']}` - ${item['price']} - {description}\n"

                has_missing = any((getattr(it, "missing_modifiers", []) for it in self.call_state.items))
                state_obj = ConversationState(
                    order_type=self.call_state.order_type or None,
                    has_missing_required_fields=bool(has_missing),
                )
                menu_obj = Menu(raw_text=menu_str)
                # Build all dynamic sections your prompt expects
                context_str = self._build_logic_prompt()
                order_str = "\nORDEN ACTUAL:\n" + ("Vacía" if not self.call_state.items else "")
                if self.call_state.items:
                    total = 0
                    for it in self.call_state.items:
                        total += it.final_price * it.quantity
                    order_str += f"\nTOTAL: ${total:.2f}\n"
                customer_str = f"CLIENTE:\nNombre: {self.call_state.user_name or 'Pendiente'}\nTeléfono: {self.call_state.user_phone or 'Pendiente'}\nTipo pedido: {self.call_state.order_type or 'No especificado'}\n"
                order_status_str = "\nESTADO DEL PEDIDO:\n"
                if self.call_state.order_confirmed_in_pos:
                    order_status_str += "✅ CONFIRMADO - Pedido enviado a cocina\n"
                elif self.call_state.items:
                    order_status_str += "📋 LISTO PARA CONFIRMAR - Usa confirm_order() para enviar a cocina\n"
                else:
                    order_status_str += "⏳ EN PROCESO - Falta completar modificadores\n"
                tool_history_str = "\nACCIONES RECIENTES:\n"
                if self.call_state.recent_tool_calls:
                    for call in self.call_state.recent_tool_calls[-5:]:
                        tool_history_str += f"- {call['tool']}: {call['result']}\n"
                else:
                    tool_history_str += "Ninguna\n"
                guidelines = ""
                past_context_str = self._fetch_past_conversation_context()
                past_orders_str = self._fetch_past_orders()

                actions = b.PlanActions(
                    user_message=message,
                    state=state_obj,
                    menu=menu_obj,
                    restaurant_name=self.restaurant_config.get("name", ""),
                    context="",
                    order_str=order_str,
                    customer_str=customer_str,
                    order_status_str=order_status_str,
                    past_context_str=past_context_str,
                    past_orders_str=past_orders_str,
                    tool_history_str=tool_history_str,
                    guidelines=guidelines,
                )
                # Convert typed actions into a uniform dispatch map
                function_calls = []
                for action in actions or []:
                    # Each action has a discriminant field `tool_name`
                    name = getattr(action, "tool_name", "")
                    args = action.model_dump()
                    args.pop("tool_name", None)
                    function_calls.append({"name": name, "args": args})
                if self.with_logs:
                    self._add_admin_portal_log({
                        "type": "system",
                        "title": "[Contents]: Gemini BAML logic parts",
                        "body": json.dumps(function_calls)
                    })
            else:
                # 1B: Call the Logic LLM (Gemini) with tool calling
                logic_response = await self.gemini_client.aio.models.generate_content(
                    model=self.model_name, # Use the powerful model for logic
                    contents=contents,
                    config=types.GenerateContentConfig(
                        tools=tools,
                        tool_config=tool_config,
                        system_instruction=logic_system_prompt,
                        temperature=0.0
                    ),
                )

            # 1C: Execute the tool calls returned by the Logic LLM
            briefing = TalkLLMInput()
            if not use_baml_available:
                function_calls = logic_response.candidates[0].content.parts
                if self.with_logs:
                    if function_calls:
                        parts_serialized = []
                        for part in function_calls:
                            serialized_part = serialize(part)
                            serialized_part.pop("thought_signature", None)
                            parts_serialized.append(serialized_part)

                        parsed_parts = json.dumps(parts_serialized, ensure_ascii=False, indent=2)

                        self._add_admin_portal_log({
                            "type": "system",
                            "title": "[Contents]: Gemini contents parts",
                            "body": parsed_parts
                        })
            
            if not function_calls:
                 # This is a fallback in case the LLM violates instructions and doesn't call a tool
                print("Warning: Logic LLM did not return a function call.")

                self._add_admin_portal_log({
                    "type": "system",
                    "title": "[Warning]: LLM logic not func call"
                })

                briefing.executed_actions.append(ActionSummary(
                    tool_name="provide_direct_response_instruction",
                    tool_args={"instruction": "No estoy seguro de cómo responder. Por favor, reformula tu pregunta."},
                    tool_result="No estoy seguro de cómo responder. Por favor, reformula tu pregunta."
                ))
            else:
                # This is the primary path
                tool_map = {
                    "add_item_to_order": self.add_item_to_order,
                    "add_modifier_to_item": self.add_modifier_to_item,
                    "remove_modifier_from_item": self.remove_modifier_from_item,
                    "remove_item_from_order": self.remove_item_from_order,
                    "update_customer_info": self.update_customer_info,
                    "confirm_suggested_address": self.confirm_suggested_address,
                    "process_location_coordinates": self.process_location_coordinates,
                    "confirm_order": self.confirm_order,
                    "reset_order": self.reset_order,
                    "request_order_status_update": self.request_order_status_update,
                    "request_order_cancel": self.request_order_cancel,
                }

                for part in function_calls:
                    if use_baml_available:
                        tool_name = part.get("name")
                        tool_args = part.get("args", {})
                        if not tool_name:
                            continue
                    else:
                        if not part.function_call:
                            continue
                        fn_call = part.function_call
                        tool_name = fn_call.name
                        tool_args = dict(fn_call.args)

                    print(f"🔧 EXECUTING TOOL | {tool_name} | Args: {tool_args}")
                    self._add_admin_portal_log({
                        "type": "info",
                        "title": f"[Tool]: Exec {tool_name}",
                        "body": json.dumps(tool_args)
                    })

                    if tool_name == "provide_direct_response_instruction":
                        # This is our dummy tool. The "result" is just the instruction itself.
                        tool_result = tool_args.get("instruction", "No se proporcionó instrucción.")
                    elif tool_name in tool_map:
                        # Handle optional parameters for specific tools
                        if tool_name == "add_item_to_order" and "quantity" not in tool_args:
                            tool_args["quantity"] = 1
                        elif tool_name == "remove_item_from_order" and "quantity" not in tool_args:
                            tool_args["quantity"] = 1
                        
                        # Execute the real tool
                        tool_result = await tool_map[tool_name](**tool_args)
                    else:
                        tool_result = f"Error: La herramienta '{tool_name}' no fue encontrada."

                    print(f"✅ TOOL RESULT | {tool_name} | Result: {str(tool_result)}")
                    self._add_admin_portal_log({
                        "type": "info",
                        "title": "[Tool]: Result tool",
                        "body": f"- Tool: {tool_name}\n\n- Result: {str(tool_result)}"
                    })

                    # Add the action and its result to our briefing
                    briefing.executed_actions.append(ActionSummary(
                        tool_name=tool_name,
                        tool_args=tool_args,
                        tool_result=str(tool_result)
                    ))

            # =================================================================
            # STAGE 2: TRANSLATION & RESPONSE
            # =================================================================
            
            # 2A: Call the Talk LLM with the completed briefing
            if use_baml_available:
                actions_serialized: List[TalkActionSummary] = []
                actions_summary_lines: List[str] = []
                for a in briefing.executed_actions:
                    try:
                        tool_args_json = json.dumps(a.tool_args, ensure_ascii=False)
                    except Exception:
                        tool_args_json = "{}"
                    actions_serialized.append(
                        TalkActionSummary(
                            tool_name=a.tool_name,
                            tool_args_json=tool_args_json,
                            tool_result=a.tool_result,
                        )
                    )
                    if a.tool_name == "provide_direct_response_instruction":
                        actions_summary_lines.append(f"- Instrucción a seguir: {a.tool_args.get('instruction')}")
                    else:
                        actions_summary_lines.append(
                            f"- Acción: {a.tool_name}({tool_args_json})\n  - Resultado: {a.tool_result}"
                        )

                # Recreate the original talk prompt payload to match content exactly
                talk_system_prompt = self._build_talk_prompt()
                conversation_history_json = json.dumps(self.call_state.conversation_log[-6:], indent=2, ensure_ascii=False)
                actions_str = "\n".join(actions_summary_lines)
                prompt_for_talk_llm = (
                    f"{talk_system_prompt}\n\n"
                    f"[HISTORIAL DE CONVERSACIÓN RECIENTE]\n{conversation_history_json}\n\n"
                    f"[ACCIONES EJECUTADAS Y SUS RESULTADOS]\n{actions_str}\n\n"
                    f"Basado en el historial y el resultado de las acciones, comunica al usuario las acciones y estado actual."
                )

                # Limit conversation history for Talk LLM to prevent token overflow
                limited_conversation_log = self._limit_conversation_history(self.call_state.conversation_log)
                
                talk_input = TalkInput(
                    instruction=prompt_for_talk_llm,
                    executed_actions=actions_serialized,
                    conversation_log=json.dumps(limited_conversation_log, ensure_ascii=False),
                )
                final_bot_response = b.GenerateResponse(input=talk_input)
            else:
                # Limit conversation history for Talk LLM to prevent token overflow
                limited_conversation_log = self._limit_conversation_history(self.call_state.conversation_log)
                final_bot_response = await self._generate_natural_response(briefing, limited_conversation_log)

            # 2B: Log and return the final response
            self.call_state.conversation_log.append({"timestamp": datetime.now().isoformat(), "speaker": "assistant", "message": final_bot_response})
            print(f"🤖 BOT RESPONSE | {final_bot_response}")

            if self.with_logs:
                state_for_logging = self._serialize_call_state_for_logging()
                self._add_admin_portal_log({
                    "type": "system",
                    "title": "[Logic]: Post State",
                    "body": json.dumps(state_for_logging)
                })

            return final_bot_response

        except Exception as e:
            logger.exception("FATAL Error in process_message loop")
            self._add_admin_portal_log({
                "type": "error",
                "title": "[Error]: Fatal process_message loop",
                "body": f"Fatal: {e}"
            })
            return "Disculpa, estoy teniendo problemas técnicos en este momento. Por favor, intenta de nuevo en unos minutos. 🤖"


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
        self.gemini_model = "gemini-2.5-flash-preview-05-20"

        self.persistence_path = persistence_path
        self.sessions: Dict[str, Dict[str, Any]] = self._load_sessions()
        self.restaurant_manager = get_restaurant_manager()

    def _load_sessions(self) -> Dict[str, Dict[str, Any]]:
        """Load persisted sessions from file with error recovery."""
        try:
            if os.path.exists(self.persistence_path):
                with open(self.persistence_path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                    
                # Try to clean up any problematic Unicode before parsing
                cleaned_content = self._clean_unicode_surrogates_from_text(content)
                
                try:
                    return json.loads(cleaned_content)
                except json.JSONDecodeError as json_err:
                    print(f"JSON decode error loading sessions: {json_err}")
                    # Try to create a backup of the corrupted file
                    backup_path = f"{self.persistence_path}.corrupted.{int(datetime.now().timestamp())}"
                    try:
                        import shutil
                        shutil.copy2(self.persistence_path, backup_path)
                        print(f"Backed up corrupted session file to: {backup_path}")
                    except Exception:
                        pass
                    
                    # Return empty sessions to start fresh
                    return {}
                    
        except Exception as e:
            print(f"Error loading sessions: {e}")
        return {}
    
    def _clean_unicode_surrogates_from_text(self, text: str) -> str:
        """Clean Unicode surrogates from raw text."""
        try:
            # Remove or replace problematic Unicode characters
            cleaned = text.encode('utf-8', errors='replace').decode('utf-8')
            
            # Remove any remaining Unicode escape sequences that couldn't be processed
            import re
            cleaned = re.sub(r'\\u[dD][89aAbBcCdDeEfF][0-9a-fA-F]{2}', '', cleaned)  # Remove surrogates
            
            return cleaned
        except Exception as e:
            print(f"Error cleaning Unicode from text: {e}")
            return text

    def _save_sessions(self):
        """Save sessions to file with atomic write."""
        try:
            os.makedirs(os.path.dirname(self.persistence_path), exist_ok=True)
            
            # Clean up any problematic Unicode characters before saving
            cleaned_sessions = self._clean_unicode_data(self.sessions)
            
            # Write to temporary file first, then rename (atomic operation)
            temp_path = f"{self.persistence_path}.tmp"
            with open(temp_path, "w", encoding="utf-8", errors="replace") as f:
                json.dump(cleaned_sessions, f, ensure_ascii=True, indent=2)
            
            # Atomic rename (on most filesystems)
            if os.path.exists(temp_path):
                if os.path.exists(self.persistence_path):
                    # Create backup of current file
                    backup_path = f"{self.persistence_path}.backup"
                    try:
                        import shutil
                        shutil.copy2(self.persistence_path, backup_path)
                    except Exception:
                        pass
                
                # Atomic rename
                import shutil
                shutil.move(temp_path, self.persistence_path)
                
        except Exception as e:
            print(f"Error saving sessions: {e}")
            # Clean up temp file if it exists
            temp_path = f"{self.persistence_path}.tmp"
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass
    
    def _clean_unicode_data(self, data):
        """Recursively clean Unicode surrogate characters from data."""
        if isinstance(data, str):
            # Remove or replace problematic Unicode characters
            try:
                # Try to encode/decode to catch surrogates
                data.encode('utf-8', errors='strict')
                return data
            except UnicodeEncodeError:
                # Replace problematic characters
                return data.encode('utf-8', errors='replace').decode('utf-8')
        elif isinstance(data, dict):
            return {key: self._clean_unicode_data(value) for key, value in data.items()}
        elif isinstance(data, list):
            return [self._clean_unicode_data(item) for item in data]
        else:
            return data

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
            "formatted_address": call_state.formatted_address,
            "suggested_address": call_state.suggested_address,
            "payment_link": call_state.payment_link,
            "payment_id": call_state.payment_id,
            # "payment_status": call_state.payment_status,
            # "payment_method": call_state.payment_method,
            "order_total": call_state.order_total,
            "order_confirmed_in_pos": call_state.order_confirmed_in_pos,
            "last_order_id": call_state.last_order_id,
            "last_order_status": call_state.last_order_status,
            "order_status_history": call_state.order_status_history,
            "outbound_messages": call_state.outbound_messages,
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
        call_state.formatted_address = data.get("formatted_address")
        call_state.suggested_address = data.get("suggested_address")
        call_state.payment_link = data.get("payment_link")
        call_state.payment_id = data.get("payment_id")
        # call_state.payment_status = data.get("payment_status")
        # call_state.payment_method = data.get("payment_method")
        call_state.order_total = data.get("order_total")
        call_state.order_confirmed_in_pos = data.get("order_confirmed_in_pos", False)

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

        # Extended fields recovery (safe defaults)
        call_state.last_order_id = data.get("last_order_id")
        call_state.last_order_status = data.get("last_order_status")
        call_state.order_status_history = data.get("order_status_history", [])
        call_state.outbound_messages = data.get("outbound_messages", [])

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
