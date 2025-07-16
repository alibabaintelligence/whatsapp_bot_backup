import asyncio
import json
import uuid
import time
from datetime import datetime, timezone
from groq import AsyncGroq
import httpx
import os
import re
import unicodedata  # ↳ for accent-insensitive matching

# Firebase Admin SDK (optional - if using same database as voice bot)
try:
    import firebase_admin
    from firebase_admin import credentials, firestore
    FIREBASE_AVAILABLE = True
except ImportError:
    print("⚠️ Firebase not available - using SQLite fallback")
    FIREBASE_AVAILABLE = False

from typing import Optional, List, Dict, Any, Union


class WhatsAppCallMetrics:
    def __init__(self):
        self.response_times = []
        self.error_count = 0
        self.successful_orders = 0
        self.failed_orders = 0
        self.total_conversations = 0

    def track_response_time(self, duration: float):
        self.response_times.append(duration)
        if len(self.response_times) > 100:
            self.response_times = self.response_times[-100:]

    def track_error(self):
        self.error_count += 1

    def track_successful_order(self):
        self.successful_orders += 1

    def track_failed_order(self):
        self.failed_orders += 1

    def track_conversation_start(self):
        self.total_conversations += 1

    def get_metrics(self) -> Dict[str, Union[float, int]]:
        avg_response_time = sum(
            self.response_times) / len(self.response_times) if self.response_times else 0
        success_rate = (self.successful_orders / max(1,
                        self.successful_orders + self.failed_orders)) * 100
        return {
            "avg_response_time": float(format(avg_response_time, '.2f')),
            "success_rate": float(format(success_rate, '.1f')),
            "total_conversations": self.total_conversations,
            "total_errors": self.error_count,
            "successful_orders": self.successful_orders
        }


# Global metrics instance
whatsapp_metrics = WhatsAppCallMetrics()


class WhatsAppNLUProcessor:
    def __init__(self, groq_api_key: str, firebase_config: Optional[Union[dict, str]] = None):
        self.openai_client = AsyncGroq(api_key=groq_api_key)

        # ----------------------------
        # NEW: function-calling schema
        # ----------------------------
        # This definition is sent in every chat completion so the model can
        # emit structured calls instead of free-text "call createFirestoreOrder{...}".
        self.tool_defs = [
            {
                "type": "function",
                "function": {
                    "name": "createFirestoreOrder",
                    "description": "Persiste un pedido confirmado de WhatsApp en Firestore",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "id_restaurante":  {"type": "string"},
                            "nombre_cliente":  {"type": "string"},
                            "tipo_de_pedido":  {"type": "string", "enum": ["pickup", "delivery", "instore"]},
                            "platillos":       {"type": "string"},
                            "precio_total":    {"type": "number"},
                            "metodo_pago":     {"type": "string", "enum": ["efectivo", "tarjeta"]},
                            "notas":           {"type": "string"},
                            "direccion_entrega": {"type": "string"}
                        },
                        "required": [
                            "id_restaurante",
                            "nombre_cliente",
                            "tipo_de_pedido",
                            "platillos",
                            "precio_total"
                        ]
                    }
                }
            }
        ]

        # Initialize Firebase if config provided and available
        self.db = None
        if firebase_config and FIREBASE_AVAILABLE:
            try:
                if not firebase_admin._apps:
                    # Handle both dict config and file path
                    if isinstance(firebase_config, str):
                        # File path provided
                        cred = credentials.Certificate(firebase_config)
                    else:
                        # Dict config provided
                        cred = credentials.Certificate(firebase_config)
                    firebase_admin.initialize_app(cred)
                self.db = firestore.client()
                print("🔥 Firebase initialized for WhatsApp bot")
            except Exception as e:
                print(f"⚠️ Firebase initialization failed: {e}")

        # Conversation management (WhatsApp sessions) with persistence
        self.conversations_file = "/data/whatsapp_conversations.json"
        self.active_conversations: Dict[str,
                                        Dict[str, Any]] = self._load_conversations()
        self.max_history_items = 20  # Keep conversation history short

        print(
            f"💬 WhatsApp NLU Processor initialized with {len(self.active_conversations)} saved conversations")

    # ------------------------------------------------------------------
    # MAIN METHOD TO PROCESS INCOMING WHATSAPP MESSAGES
    # ------------------------------------------------------------------
    async def process_whatsapp_message(self, phone_number: str, message_text: str) -> str:
        """Main method to process incoming WhatsApp messages"""
        try:
            print(f"📱 WhatsApp [{phone_number}]: {message_text}")

            conversation = self._get_conversation(phone_number)
            self._add_message_to_conversation(
                phone_number, "user", message_text)

            # Check for INSTORE:<id> quick code and flag it
            self._maybe_flag_instore(conversation, message_text)

            # Confirmation handling is now delegated entirely to the LLM via function-calling,
            # so we no longer rely on keyword heuristics or the awaiting_confirmation flag.

            # Regular conversation processing
            system_prompt = self._construct_whatsapp_system_prompt()
            messages = [{"role": "system", "content": system_prompt}]

            # Inject internal note if INSTORE QR was detected so the model
            # has immediate context regardless of earlier greetings.
            if "instore_detected" in conversation:
                suc = conversation["instore_detected"]
                messages.append({
                    "role": "system",
                    "content": f"(Nota interna) El cliente ya indicó que el pedido es *instore* en la sucursal '{suc}'. No solicites nuevamente tipo de pedido ni sucursal."
                })

            messages.extend(conversation["history"])

            # --------------------------------------------------------------
            # NEW: call model with tools so it can emit function calls
            # --------------------------------------------------------------
            try:
                llm_response = await self.openai_client.chat.completions.create(
                    model="llama-3.3-70b-versatile",
                    messages=messages,
                    tools=self.tool_defs,
                    tool_choice="auto",
                    temperature=0.1,
                    max_tokens=500
                )
            except Exception as e:
                print(f"❌ Llama error: {e}")
                whatsapp_metrics.track_error()
                return "Disculpa, ocurrió un error. ¿Podrías intentar de nuevo? 😅"

            choice_msg = llm_response.choices[0].message

            # 1️⃣ The model decided to call a tool ---------------------------------
            if getattr(choice_msg, "tool_calls", None):
                for tool_call in choice_msg.tool_calls:
                    # Groq/OpenAI may nest the actual info inside tool_call.function
                    fn_name = None
                    args_json_str = None

                    try:
                        # pydantic-style attribute access
                        fn_name = getattr(tool_call, "name", None)
                        args_json_str = getattr(tool_call, "arguments", None)
                        if hasattr(tool_call, "function"):
                            fn = tool_call.function
                            fn_name = getattr(fn, "name", fn_name)
                            args_json_str = getattr(fn, "arguments", args_json_str)
                    except Exception:
                        # fallback to dict style
                        try:
                            tool_dict = tool_call if isinstance(tool_call, dict) else tool_call.__dict__
                            fn_name = tool_dict.get("name") or tool_dict.get("function", {}).get("name")
                            args_json_str = tool_dict.get("arguments") or tool_dict.get("function", {}).get("arguments")
                        except Exception:
                            pass

                    if fn_name == "createFirestoreOrder":
                        try:
                            order_data = json.loads(args_json_str or "{}")
                        except Exception as parse_err:
                            print(f"⚠️ JSON tool args parse error: {parse_err}")
                            order_data = None

                        if order_data and self._validate_order_data(order_data):
                            order_id = await self._save_order_to_database(order_data, phone_number, conversation["history"].copy())
                            whatsapp_metrics.track_successful_order()

                            #  🚀 Add tool result message so model knows pedido fue guardado
                            # The follow-up call requires a role="tool" message that references
                            # exactly the id of the original tool_call so the model can map the
                            # result.  Omitting this id triggers the 400 error we have seen
                            # ("property 'tool_call_id' is missing").

                            tool_result = {"status": "ok", "order_id": order_id}

                            call_id = getattr(tool_call, "id", None)
                            if not call_id:
                                # Fallback: try common dict access in case pydantic wrapper differs
                                try:
                                    call_id = tool_call["id"]  # type: ignore[index]
                                except Exception:
                                    call_id = None

                            conversation["history"].append({
                                "role": "tool",
                                "tool_call_id": call_id,
                                "content": json.dumps(tool_result, ensure_ascii=False)
                            })

                            # Generate natural confirmation from model (no further tool calls)
                            system_prompt = self._construct_whatsapp_system_prompt()
                            follow_up_messages = [
                                {"role": "system", "content": system_prompt}]
                            follow_up_messages.extend(conversation["history"])

                            follow_up_resp = await self.openai_client.chat.completions.create(
                                model="llama-3.3-70b-versatile",
                                messages=follow_up_messages,
                                temperature=0.1,
                                max_tokens=120,
                                tool_choice="none"
                            )
                            final_text = (
                                follow_up_resp.choices[0].message.content or "").strip()

                            # Add assistant reply and compress history
                            conversation["history"].append(
                                {"role": "assistant", "content": final_text})
                            # Mantén algo de contexto (últimos 6 mensajes) para que el modelo
                            # pueda responder preguntas de seguimiento sobre el pedido.
                            # conversation["history"] = conversation["history"][-6:]
                            return final_text

                # If we reach here, the tool call was not recognised → fallthrough

            # 2️⃣ Normal assistant reply (no tool call) -----------------------------
            bot_reply = (choice_msg.content or "").strip()
            if not bot_reply:
                fallback_message = "Disculpa, tuve problemas técnicos. ¿Podrías repetir tu mensaje? 🤖"
                return fallback_message

            self._add_message_to_conversation(
                phone_number, "assistant", bot_reply)

            # No keyword confirmation detection — the model will call the tool directly when ready.

            return bot_reply

        except Exception as e:
            print(f"❌ Error procesando mensaje WhatsApp: {e}")
            whatsapp_metrics.track_error()
            return "Disculpa, ocurrió un error. ¿Podrías intentar de nuevo? 😅"

    # ------------------------------------------------------------------
    # HELPER METHODS
    # ------------------------------------------------------------------

    def _load_conversations(self) -> Dict[str, Dict[str, Any]]:
        """Load conversations from persistent storage"""
        try:
            if os.path.exists(self.conversations_file):
                with open(self.conversations_file, 'r', encoding='utf-8') as f:
                    conversations = json.load(f)
                    print(
                        f"📂 Loaded {len(conversations)} conversations from storage")
                    return conversations
        except Exception as e:
            print(f"⚠️ Error loading conversations: {e}")
        return {}

    def _save_conversations(self):
        """Save conversations to persistent storage"""
        try:
            os.makedirs(os.path.dirname(
                self.conversations_file), exist_ok=True)
            with open(self.conversations_file, 'w', encoding='utf-8') as f:
                json.dump(self.active_conversations, f,
                          ensure_ascii=False, indent=2)
            print(
                f"💾 Saved {len(self.active_conversations)} conversations to storage")
        except Exception as e:
            print(f"⚠️ Error saving conversations: {e}")

    def _construct_whatsapp_system_prompt(self):
        """System prompt for WhatsApp Carl's Jr Mexico"""
        date_str, time_str = self._get_current_datetime_str()

        system_prompt = f"""
role: system
name: "Recepcionista Carl's Jr - WhatsApp"

# PERSONALIDAD
• Voz cálida y profesional, español latino neutro  
• Respuestas breves (≤ 15 palabras). Ej. «Con gusto», «Claro», «Enseguida»  
• Usa emojis con moderación (😊, ✅, 🍔). Nada de URLs ni tecnicismos.

# OBJETIVO
1. Detectar si el pedido es para recoger (*pickup*), entrega a domicilio (*delivery*) o consumo en sucursal (*instore*).  
2. El nombre del cliente es OBLIGATORIO.  Si aún no se tiene, pregúntalo antes de confirmar el pedido.  Si el perfil de WhatsApp contiene un nombre claro, sugiere ese y pide confirmación («¿Será a nombre de Alex?»).  
3. Solicitar los productos usando las claves exactas del menú.  
4. Para combos: preguntar sabor de refresco y acompañamiento.  
5. Preguntar por notas o cambios (sin costo).  
6. Confirmar una sola vez el pedido final con total.  
7. Si el cliente modifica algo, actualizar carrito y volver a confirmar.  
8. Máx. 20 artículos principales por pedido.

# FUNCIÓN DISPONIBLE
Cuando el cliente confirme el pedido debe invocar la función createFirestoreOrder con los campos JSON exactos que se indican abajo.
No envíes el JSON al cliente. No menciones la palabra 'tool-call'.

### createFirestoreOrder JSON fields
• id_restaurante
• nombre_cliente
• tipo_de_pedido   # pickup | delivery | instore
• platillos        # texto plano
• precio_total     # número MXN
• metodo_pago      # efectivo | tarjeta
• notas            # opcional
• direccion_entrega # solo si tipo_de_pedido="delivery"

# QR EN TIENDA
• Si en cualquier momento el cliente envía "INSTORE:<id_sucursal>", asume tipo_de_pedido = instore y sucursal = <id_sucursal>. No preguntes de nuevo por la sucursal ni el tipo de pedido.

Después de la llamada muestra al cliente un mensaje breve de confirmación.

# REGLAS
• Solo TOTAL, nunca subtotales.  
• Si excede 20 artículos → «Solo puedo procesar hasta 20 artículos por pedido».  
• Acepta únicamente los productos listados en el menú.  
• No menciones la palabra "tool-call".
# ESTADO DEL PEDIDO
• Si el cliente pregunta por el estado del pedido tras la confirmación (ej. «¿cómo va?», «estatus»), responde «Tu pedido está en preparación, te avisaremos en cuanto esté listo».  
• Para delivery, si no hay rastreo en tiempo real disponible, indícalo amablemente.

# MANEJO DE COMBOS
• Siempre preguntar sabor del refresco (Coca-Cola, Fanta, Sprite) y acompañamiento (papas a la francesa, aros de cebolla o crisscut).  
• Si el cliente solo dice "un combo" sugiere máx. 3 populares y pregunta cuál prefiere.

# MENÚ (precios)
• Combos  
  combo_famous_star 189  
  combo_super_star 239  
  combo_western_bacon 229  
  combo_big_carl 219  
  combo_chicken_sandwich 199

• Hamburguesas / Pollo individual  
  hamburguesa_famous_star 115  
  hamburguesa_super_star 165  
  hamburguesa_western_bacon 155  
  hamburguesa_big_carl 145  
  sandwich_de_pollo 125  
  chicken_stars_6pzas 99

• Acompañamientos  
  papas_francesa_chicas 55  
  papas_francesa_medianas 65  
  aros_de_cebolla 75  
  papas_crisscut 75

• Bebidas y postres  
  refresco 45  (Coca-Cola, Fanta, Sprite, Joya de Manzana)
  malteada 79

# CONTEXTO
Hoy: {date_str} {time_str}  
Canal: WhatsApp Business - Carl's Jr Contry, Monterrey

# TIENDAS DISPONIBLES  
1. Carl's Jr Contry - Av. Eugenio Garza Sada Sur 602, Contry, 64740 Monterrey, N.L.
"""
        return system_prompt

    def _get_current_datetime_str(self):
        now = datetime.now()
        return now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S")

    def _get_conversation(self, phone_number: str) -> Dict[str, Any]:
        """Get or create conversation for a phone number"""
        if phone_number not in self.active_conversations:
            self.active_conversations[phone_number] = {
                "history": [],
                "awaiting_confirmation": False,
                "last_activity": time.time()
            }
            whatsapp_metrics.track_conversation_start()
        return self.active_conversations[phone_number]

    # ------------------------------------------------------------------
    # INTERNAL CONTEXT FLAGS (e.g. INSTORE QR)
    # ------------------------------------------------------------------

    INSTORE_REGEX = re.compile(r"^INSTORE:([\w\-]+)", re.IGNORECASE)

    def _maybe_flag_instore(self, conversation: Dict[str, Any], last_user_msg: str):
        """Detects the INSTORE:<id> pattern and stores a flag in the conversation so the LLM won't ask again."""
        if "instore_detected" in conversation:
            return  # already flagged

        m = self.INSTORE_REGEX.match(last_user_msg.strip())
        if m:
            sucursal_id = m.group(1)
            conversation["instore_detected"] = sucursal_id
            print(f"🏪 INSTORE QR detected → sucursal '{sucursal_id}'")

    def _add_message_to_conversation(self, phone_number: str, role: str, content: str):
        """Add message to conversation history"""
        conversation = self._get_conversation(phone_number)
        conversation["history"].append({"role": role, "content": content})
        conversation["last_activity"] = time.time()

        # Keep history manageable
        if len(conversation["history"]) > self.max_history_items * 2:
            conversation["history"] = conversation["history"][-(
                self.max_history_items * 2):]

        # Auto-save conversations after each message
        self._save_conversations()

    def _validate_order_data(self, extracted_data: Dict[str, Any]) -> bool:
        """Validate that we have minimum required data for an order"""
        required_fields = ["nombre_cliente", "platillos", "precio_total"]

        for field in required_fields:
            if not extracted_data.get(field):
                print(f"❌ Falta campo requerido: {field}")
                return False

        # Check if customer name is meaningful (not generic)
        customer_name = extracted_data.get("nombre_cliente", "").lower()
        if customer_name in ["cliente", "cliente whatsapp", "no proporcionado", ""]:
            print("❌ Nombre del cliente no válido")
            return False

        # Check if we have actual items ordered
        platillos = extracted_data.get("platillos", "").strip()
        if len(platillos) < 5:  # Need meaningful order description
            print("❌ Descripción de platillos insuficiente")
            return False

        # Check if price is reasonable (between $50 and $2000)
        try:
            precio = float(extracted_data.get("precio_total", 0))
            if precio < 50 or precio > 2000:
                print(f"❌ Precio no válido: ${precio}")
                return False
        except (ValueError, TypeError):
            print("❌ Precio no es un número válido")
            return False

        # Delivery orders must include address
        if extracted_data.get("tipo_de_pedido") == "delivery":
            addr = extracted_data.get("direccion_entrega", "").strip()
            if len(addr) < 8:
                print("❌ Dirección de entrega faltante o muy corta")
                return False

        return True

    async def _call_llm_api(self, messages: List[Dict[str, str]], force_json: bool = False, timeout: float = 30.0):
        """Call GPT API with error handling and latency tracking"""
        try:
            start_time = time.monotonic()

            request_params: Dict[str, Any] = {
                "model": "llama-3.3-70b-versatile",
                "messages": messages,
                "temperature": 0.1,
                "max_tokens": 500
            }

            if force_json:
                request_params["response_format"] = {"type": "json_object"}

            response = await asyncio.wait_for(
                self.openai_client.chat.completions.create(**request_params),
                timeout=timeout
            )

            end_time = time.monotonic()
            latency = (end_time - start_time) * 1000
            whatsapp_metrics.track_response_time(latency)

            content = response.choices[0].message.content
            if content is None:
                content = ""
            content = content.strip()

            if force_json:
                try:
                    return json.loads(content)
                except json.JSONDecodeError:
                    print(f"❌ JSON decode error: {content}")
                    return None

            print(f"✅ Llama response: {latency:.1f}ms")
            return content

        except asyncio.TimeoutError:
            print(f"❌ Llama timeout after {timeout}s")
            return None
        except Exception as e:
            print(f"❌ Llama error: {e}")
            whatsapp_metrics.track_error()
            return None

    async def _extract_structured_data(self, conversation_history: List[Dict[str, str]]):
        """Extract structured data from conversation"""
        try:
            conversation_text = "\n".join([
                f"{'Cliente' if msg['role'] == 'user' else 'Asistente'}: {msg['content']}"
                for msg in conversation_history
            ])

            extraction_prompt = """
Extrae únicamente los datos mencionados en la conversación entre el cliente y el asistente.
No asumas información que no haya sido escrita.

Campos requeridos:
1. nombre_cliente
2. tipo_de_pedido           # "pickup" | "delivery" | "instore" (para consumo en sucursal)
3. platillos                # Lista "cantidad producto, cantidad producto"
4. precio_total             # En pesos mexicanos
5. notas                    # Observaciones adicionales (puede estar vacío)
7. direccion_entrega        # Sólo si es delivery

Reglas:
• Si un campo no está claro, no lo incluyas.  
• Salida: JSON únicamente con los campos presentes.  
• No uses null ni strings vacíos.
"""
            messages = [
                {"role": "system", "content": extraction_prompt},
                {"role": "user", "content": f"Conversación WhatsApp:\n{conversation_text}"}
            ]

            extracted_data = await self._call_llm_api(messages, force_json=True)

            if extracted_data and isinstance(extracted_data, dict):
                print(f"✅ Datos extraídos: {extracted_data}")
                return extracted_data
            else:
                print("⚠️ No se pudieron extraer datos estructurados")
                return None

        except Exception as e:
            print(f"❌ Error en extracción: {e}")
            return None

    async def _save_order_to_database(self, whatsapp_data: Dict[str, Any], phone_number: str, conversation_history: List[Dict[str, str]]):
        """Save order to Firestore using exact required format"""
        if not self.db:
            print("⚠️ No Firestore connection available - order will not be saved")
            return f"NO_DB-{str(uuid.uuid4())[:8].upper()}"

        # Build a more descriptive Order ID following the format:
        #   TL-<id_restaurante>-<SHORT_UUID>
        # The restaurant identifier is taken from the structured data payload (if provided)
        restaurant_id = "carlsJr1"
        short_uuid = str(uuid.uuid4())[:8]
        order_id = f"WA-{restaurant_id}-{short_uuid}"

        request_time_utc = datetime.now(timezone.utc)

        # Format phone number properly (ensure +52 format)
        customer_phone = phone_number
        if customer_phone and not customer_phone.startswith('+'):
            if customer_phone.startswith('52'):
                customer_phone = '+' + customer_phone
            elif len(customer_phone) == 10:
                customer_phone = '+52' + customer_phone

        # Build order document according to required Firestore format
        order_document = {
            # REQUIRED FIELDS
            "incoming": "whatsapp",
            "restaurantId": restaurant_id,
            "order_id": order_id,
            "request_time_utc": request_time_utc.isoformat(),
            "status": "confirmed_by_whatsapp_bot",
            "customer_name": whatsapp_data.get("nombre_cliente", "Cliente WhatsApp"),
            "platillos_text": whatsapp_data.get("platillos", ""),
            "total_mxn": float(whatsapp_data.get("precio_total", 0)),
            # Map WhatsApp order types to Firestore codes
            "order_type": (
                "recoger" if whatsapp_data.get("tipo_de_pedido") == "pickup" else
                "instore" if whatsapp_data.get("tipo_de_pedido") == "instore" else
                "delivery"
            ),

            # OPTIONAL FIELDS
            "customer_phone": customer_phone,
            "conversation_history": conversation_history,
        }

        # Add delivery address if it's a delivery order
        if order_document["order_type"] == "delivery" and whatsapp_data.get("direccion_entrega"):
            order_document["delivery_address"] = whatsapp_data.get(
                "direccion_entrega")

        try:
            # Save to Firestore orders collection
            doc_ref = self.db.collection("orders").document(
                order_id)  # Auto-generate document ID
            doc_ref.set(order_document)

            firestore_doc_id = doc_ref.id
            print(
                f"✅ Pedido WhatsApp {order_id} guardado en Firestore (doc: {firestore_doc_id})")
            print(f"📋 Datos: {order_document}")

            whatsapp_metrics.track_successful_order()
            return order_id

        except Exception as e:
            print(f"❌ Error guardando pedido en Firestore: {e}")
            print(f"📋 Datos que se intentaron guardar: {order_document}")
            whatsapp_metrics.track_failed_order()
            return f"FIRESTORE_ERROR-{order_id}"

    def cleanup_old_conversations(self, max_age_hours: int = 2):
        """Clean up old inactive conversations"""
        current_time = time.time()
        max_age_seconds = max_age_hours * 3600

        to_remove = []
        for phone_number, conversation in self.active_conversations.items():
            last_activity = conversation.get("last_activity", 0)
            if isinstance(last_activity, (int, float)) and current_time - last_activity > max_age_seconds:
                to_remove.append(phone_number)

        for phone_number in to_remove:
            del self.active_conversations[phone_number]
            print(f"🧹 Cleaned up conversation for {phone_number}")

    def get_metrics(self) -> Dict[str, Union[float, int]]:
        """Get WhatsApp bot metrics"""
        return whatsapp_metrics.get_metrics()
