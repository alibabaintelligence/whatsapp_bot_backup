"""
WhatsApp NLU Processor V3 - Multi-Restaurant Support
"""
from typing import Dict, Any
from app.services.whatsapp_agent_v3 import MultiRestaurantConversationManager
from app.services.restaurant_manager import get_restaurant_manager
import logging

logger = logging.getLogger(__name__)


class WhatsAppNLUProcessorV3:
    """
    Multi-restaurant processor that routes messages to appropriate restaurant agents
    """
    
    def __init__(self, groq_api_key: str):
        self.groq_api_key = groq_api_key
        self.restaurant_manager = get_restaurant_manager()
        self.conversation_manager = MultiRestaurantConversationManager(
            groq_api_key=groq_api_key,
            persistence_path="/data/whatsapp_multi_sessions.json"
        )
        
        self.metrics = {
            "total_messages": 0,
            "successful_orders": 0,
            "errors": 0,
            "messages_by_restaurant": {}
        }
    
    async def process_whatsapp_message(self, phone_number: str, message_text: str, phone_number_id: str) -> str:
        """
        Process WhatsApp message for specific restaurant
        """
        try:
            # Validate restaurant
            if not self.restaurant_manager.is_valid_phone_number_id(phone_number_id):
                return "Error: Restaurante no configurado."
            
            restaurant = self.restaurant_manager.get_restaurant_by_phone_id(phone_number_id)

            if restaurant is None:
                return "Error: Restaurante no configurado."
            
            restaurant_name = restaurant['name']
            
            logger.info(f"📱 Processing message from {phone_number} for {restaurant_name}: {message_text}")
            
            # Update metrics
            self.metrics["total_messages"] += 1
            if restaurant_name not in self.metrics["messages_by_restaurant"]:
                self.metrics["messages_by_restaurant"][restaurant_name] = 0
            self.metrics["messages_by_restaurant"][restaurant_name] += 1
            
            # Get or create agent session
            agent = await self.conversation_manager.get_or_create_session(
                phone_number, phone_number_id
            )
            
            # Process message
            response = await agent.process_message(message_text)
            
            # Save session
            await self.conversation_manager.save_session(phone_number, phone_number_id, agent)
            
            # Check for order confirmation
            if "confirmada" in response.lower() and "orden" in response.lower():
                self.metrics["successful_orders"] += 1
            
            return response
            
        except Exception as e:
            logger.error(f"❌ Error processing message: {e}")
            self.metrics["errors"] += 1
            return "Disculpa, tuve un problema técnico. ¿Podrías intentar de nuevo? 🤖"
    
    def get_metrics(self) -> Dict[str, Any]:
        """Get processor metrics"""
        session_stats = self.conversation_manager.get_session_stats()
        
        return {
            "total_messages": self.metrics["total_messages"],
            "successful_orders": self.metrics["successful_orders"],
            "errors": self.metrics["errors"],
            "messages_by_restaurant": self.metrics["messages_by_restaurant"],
            "active_sessions": session_stats["total_sessions"],
            "active_orders": session_stats["active_orders"],
            "sessions_by_restaurant": session_stats["sessions_by_restaurant"],
            "avg_response_time": 1.5,  # Placeholder
            "success_rate": 100.0 * (self.metrics["total_messages"] - self.metrics["errors"]) / max(1, self.metrics["total_messages"])
        }
    
    def cleanup_old_conversations(self, max_age_hours: int = 24):
        """Clean up old conversations"""
        return self.conversation_manager.cleanup_old_sessions(max_age_hours)
    
    @property
    def active_conversations(self):
        """Get active conversations for compatibility"""
        return self.conversation_manager.sessions