"""
Restaurant Manager - Handles multi-restaurant configuration and routing
"""
import json
import os
from pathlib import Path
from typing import Dict, Any, Optional, List
import logging

logger = logging.getLogger(__name__)


class RestaurantManager:
    """
    Manages restaurant configurations, menus, and routing based on phone number IDs
    """
    
    def __init__(self, config_path: str = "config/restaurants.json"):
        """Initialize the restaurant manager with configuration file"""
        self.config_path = Path(config_path)
        self.config_dir = self.config_path.parent
        self.restaurants: Dict[str, Dict[str, Any]] = {}
        self.phone_to_restaurant: Dict[str, str] = {}
        
        # Load configuration
        self._load_configuration()
        
        # Load menus for each restaurant
        self._load_menus()
        
        logger.info(f"Restaurant Manager initialized with {len(self.restaurants)} restaurants")
    
    def _load_configuration(self):
        """Load restaurant configuration from JSON file"""
        try:
            with open(self.config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
            
            self.restaurants = config.get('restaurants', {})
            
            # Create phone number ID to restaurant mapping
            for phone_id, restaurant_config in self.restaurants.items():
                self.phone_to_restaurant[phone_id] = restaurant_config['id']
            
            logger.info(f"Loaded configuration for restaurants: {list(self.phone_to_restaurant.values())}")
            
        except Exception as e:
            logger.error(f"Error loading restaurant configuration: {e}")
            raise
    
    def _load_menus(self):
        """Load menu files for each restaurant"""
        for phone_id, restaurant_config in self.restaurants.items():
            menu_file = restaurant_config.get('menu_file')
            if menu_file:
                try:
                    menu_path = self.config_dir / menu_file
                    with open(menu_path, 'r', encoding='utf-8') as f:
                        menu_data = json.load(f)
                    
                    restaurant_config['menu_data'] = menu_data
                    logger.info(f"Loaded menu for {restaurant_config['name']}")
                    
                except Exception as e:
                    logger.error(f"Error loading menu for {restaurant_config['name']}: {e}")
                    restaurant_config['menu_data'] = {
                        "restaurant_name": restaurant_config['name'],
                        "categories": [],
                        "modifiers": {}
                    }
    
    def _save_restaurants(self):
        """Save restaurant configuration back to JSON file"""
        try:
            # Create a copy of restaurants without menu_data (to avoid saving large menu data)
            config_to_save = {"restaurants": {}}
            
            for phone_id, restaurant_config in self.restaurants.items():
                config_to_save["restaurants"][phone_id] = restaurant_config.copy()
                # Remove menu_data before saving to avoid bloating the config file
                if "menu_data" in config_to_save["restaurants"][phone_id]:
                    del config_to_save["restaurants"][phone_id]["menu_data"]
            
            # Save with atomic write
            temp_path = f"{self.config_path}.tmp"
            with open(temp_path, 'w', encoding='utf-8') as f:
                json.dump(config_to_save, f, ensure_ascii=False, indent=2)
            
            # Atomic rename
            import shutil
            shutil.move(temp_path, self.config_path)
            
            logger.info(f"Restaurant configuration saved successfully")
            
        except Exception as e:
            logger.error(f"Error saving restaurant configuration: {e}")
            raise
    
    def reload_configuration(self):
        """Reload configuration from file (useful after external changes)"""
        self._load_configuration()
        self._load_menus()
        logger.info("Restaurant configuration reloaded")
    
    def get_restaurant_by_phone_id(self, phone_number_id: str) -> Optional[Dict[str, Any]]:
        """Get restaurant configuration by phone number ID"""
        return self.restaurants.get(phone_number_id)
    
    def get_restaurant_by_id(self, restaurant_id: str) -> Optional[Dict[str, Any]]:
        """Get restaurant configuration by restaurant ID"""
        for restaurant_config in self.restaurants.values():
            if restaurant_config['id'] == restaurant_id:
                return restaurant_config
        return None
    
    def get_menu_data(self, phone_number_id: str) -> Dict[str, Any]:
        """Get menu data for a specific restaurant by phone number ID"""
        restaurant = self.get_restaurant_by_phone_id(phone_number_id)
        if restaurant and 'menu_data' in restaurant:
            return restaurant['menu_data']
        
        # Return default empty menu if not found
        return {
            "restaurant_name": "Restaurant",
            "categories": [],
            "modifiers": {}
        }
    
    def get_supported_order_types(self, phone_number_id: str) -> List[str]:
        """Get supported order types for a restaurant"""
        restaurant = self.get_restaurant_by_phone_id(phone_number_id)
        if restaurant:
            return restaurant.get('supported_order_types', ['pickup'])
        return ['pickup']
    
    def get_delivery_zones(self, phone_number_id: str) -> List[str]:
        """Get delivery zones for a restaurant"""
        restaurant = self.get_restaurant_by_phone_id(phone_number_id)
        if restaurant:
            return restaurant.get('delivery_zones', [])
        return []
    
    def get_locations(self, phone_number_id: str) -> List[Dict[str, Any]]:
        """Get locations for a restaurant"""
        restaurant = self.get_restaurant_by_phone_id(phone_number_id)
        if restaurant:
            return restaurant.get('locations', [])
        return []
    
    def get_brand_voice(self, phone_number_id: str) -> str:
        """Get brand voice description for a restaurant"""
        restaurant = self.get_restaurant_by_phone_id(phone_number_id)
        if restaurant:
            return restaurant.get('brand_voice', 'Profesional y amigable')
        return 'Profesional y amigable'
    
    def get_greeting_style(self, phone_number_id: str) -> str:
        """Get greeting style for a restaurant"""
        restaurant = self.get_restaurant_by_phone_id(phone_number_id)
        if restaurant:
            return restaurant.get('greeting_style', '¡Hola! Bienvenido, ¿en qué puedo ayudarte?')
        return '¡Hola! Bienvenido, ¿en qué puedo ayudarte?'
    
    def get_order_saving_method(self, phone_number_id: str) -> str:
        """Get order saving method for a restaurant"""
        restaurant = self.get_restaurant_by_phone_id(phone_number_id)
        if restaurant:
            return restaurant.get('order_saving_method', 'default_pos')
        return 'default_pos'
    
    def is_valid_phone_number_id(self, phone_number_id: str) -> bool:
        """Check if a phone number ID is valid and configured"""
        return phone_number_id in self.restaurants
    
    def get_all_restaurants(self) -> Dict[str, Dict[str, Any]]:
        """Get all restaurant configurations"""
        return self.restaurants
    
    def get_restaurant_names(self) -> List[str]:
        """Get list of all restaurant names"""
        return [config['name'] for config in self.restaurants.values()]
    
    def validate_delivery_zone(self, phone_number_id: str, zone: str) -> bool:
        """Validate if a delivery zone is supported by the restaurant"""
        delivery_zones = self.get_delivery_zones(phone_number_id)
        return zone.lower() in [z.lower() for z in delivery_zones]
    
    def get_restaurant_stats(self) -> Dict[str, Any]:
        """Get statistics about configured restaurants"""
        return {
            "total_restaurants": len(self.restaurants),
            "restaurants": {
                config['id']: {
                    "name": config['name'],
                    "phone_number_id": config['phone_number_id'],
                    "supported_order_types": config.get('supported_order_types', []),
                    "locations_count": len(config.get('locations', [])),
                    "menu_items_count": sum(
                        len(category.get('items', []))
                        for category in config.get('menu_data', {}).get('categories', [])
                    ),
                    "modifiers_count": len(config.get('menu_data', {}).get('modifiers', {}))
                }
                for config in self.restaurants.values()
            }
        }


# Global restaurant manager instance
restaurant_manager = None


def get_restaurant_manager() -> RestaurantManager:
    """Get the global restaurant manager instance (singleton pattern)"""
    global restaurant_manager
    if restaurant_manager is None:
        config_path = os.path.join(os.path.dirname(__file__), "../../config/restaurants.json")
        restaurant_manager = RestaurantManager(config_path)
    return restaurant_manager


def get_restaurant_order_saver(phone_number_id: str):
    """Get the order saver function for a specific restaurant"""
    rm = get_restaurant_manager()
    saving_method = rm.get_order_saving_method(phone_number_id)
    restaurant = rm.get_restaurant_by_phone_id(phone_number_id)
    
    if not restaurant:
        return None
    
    # Import order saving functions
    from app.services.order_savers import (
        save_rocket_pizza_order,
        save_todo_empanadas_order,
        save_dominos_order
    )
    
    # Map saving methods to functions
    savers = {
        'rocket_pizza_pos': save_rocket_pizza_order,
        'todo_empanadas_pos': save_todo_empanadas_order,
        'dominos_pos': save_dominos_order
    }
    
    return savers.get(saving_method, save_rocket_pizza_order)  # Default fallback