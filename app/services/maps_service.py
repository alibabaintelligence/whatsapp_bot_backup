"""
Google Maps API service for geocoding and distance calculation
"""
import json
import os
import asyncio
import aiohttp
import httpx
import logging
from typing import Dict, Any, Optional, Tuple
from dataclasses import dataclass

logger = logging.getLogger(__name__)

@dataclass
class DeliveryCalculation:
    """Result of delivery distance and fee calculation"""
    distance_km: float
    delivery_fee: float
    estimated_time: int
    is_within_zone: bool
    formatted_address: str
    lat: float
    lng: float
    has_issues: bool

async def get_delivery_estimate(lat: float, lng: float) -> Optional[Dict[str, Any]]:
    """Get delivery estimate from PideDirecto API."""
    api_key = os.getenv("PIDEDIRECTO_API_KEY")
    if not api_key:
        print("PIDEDIRECTO_API_KEY not set - cannot get delivery estimate")
        return None

    url = "https://api.pidedirecto.mx/pidedirectoexternal/getDeliveryEstimate"
    headers = {
        "x-api-key": api_key,
        "Content-Type": "application/json"
    }
    data = {
        "storeId": "5f60c58c-12ca-4fc9-8184-f663fa9baf00",
        "deliveryLocation": {
            "lat": lat,
            "lng": lng
        }
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, headers=headers, json=data) as response:
                response_json = await response.json()
                print(f"🚀 [PideDirecto API] Full response: {response_json}")
                
                if response.status == 200:
                    # Enhanced logging for different scenarios
                    delivery_cost = response_json.get("deliveryCost", "0")
                    delivery_available = response_json.get("deliveryAvailable", False)
                    within_radius = response_json.get("isWithinDeliveryRadius", False)
                    not_available_reason = response_json.get("deliveryNotAvailableReason", "N/A")
                    
                    print(f"📊 [PideDirecto Analysis]:")
                    print(f"  - Delivery Cost: ${delivery_cost}")
                    print(f"  - Delivery Available: {delivery_available}")
                    print(f"  - Within Radius: {within_radius}")
                    print(f"  - Not Available Reason: {not_available_reason}")
                    driving_distance = response_json.get('drivingDistance', 0)
                    print(f"  - Driving Distance: {driving_distance} meters ({driving_distance / 1000:.1f} km)")
                    print(f"  - Driving Duration: {response_json.get('drivingDuration', 'N/A')} seconds")
                    
                    if "deliveryCost" in response_json:
                        cost = float(delivery_cost)
                        if not delivery_available:
                            print(f"⚠️ [PideDirecto] Delivery not available (reason: {not_available_reason}) but returning cost: ${cost}")
                        else:
                            print(f"✅ [PideDirecto] Delivery available, cost: ${cost}")
                        
                        return {
                            "cost": cost,
                            "available": delivery_available,
                            "within_radius": within_radius,
                            "reason": not_available_reason if not delivery_available else None
                        }
                    else:
                        print(f"❌ [PideDirecto] No deliveryCost in response")
                        return None
                else:
                    print(f"❌ [PideDirecto] HTTP Error {response.status}: {response_json}")
                    return None
    except Exception as e:
        print(f"💥 [PideDirecto] Exception calling API: {e}")
        return None

class MapsService:
    """Google Maps API integration for address validation and delivery calculations"""
    
    def __init__(self):
        self.api_key = os.getenv("GOOGLE_MAPS_API_KEY")
        if not self.api_key:
            logger.warning("GOOGLE_MAPS_API_KEY not set - maps functionality disabled")
        
        # Rocket Pizza location (Plaza Las Brisas)
        self.restaurant_location = {
            "lat": 25.6175112,
            "lng": -100.278095,
            "address": "Av Lázaro Cárdenas 1111-L-8, Torrebrisas, Las Brisas, 64790 Monterrey, N.L."
        }
    
    async def validate_address(self, address: str) -> Dict[str, Any]:
        """
        Validates an address using the Google Maps Address Validation API.
        Returns a structured dictionary. This version uses 'granularity' for a
        more reliable check.
        """
        import httpx  # Use httpx for this function as per the prompt
        api_key = os.getenv("GOOGLE_MAPS_API_KEY")
        if not api_key:
            logger.error("GOOGLE_MAPS_API_KEY not set.")
            return {"success": False, "reason": "SERVER_CONFIG_ERROR"}

        url = f"https://addressvalidation.googleapis.com/v1:validateAddress?key={api_key}"
        payload = {"address": {"regionCode": "MX", "languageCode": "es", "addressLines": [address]}}

        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(url, json=payload)
                response.raise_for_status()
                result = response.json().get("result", {})

            raw_response_log = json.dumps(result, indent=2, ensure_ascii=False)
            logger.info(f"🗺️ RAW GOOGLE VALIDATION |{raw_response_log}")

            verdict = result.get('verdict', {})
            granularity = verdict.get('validationGranularity')

            # The most reliable check: Did Google find a specific building?
            if granularity not in ['PREMISE', 'SUB_PREMISE']:
                logger.warning(f"Address '{address}' did not resolve to a specific building. Granularity: {granularity}.")
                return {
                    "success": False,
                    "reason": "NOT_A_SPECIFIC_BUILDING",
                    "suggestion": result.get("address", {}).get("formattedAddress")
                }

            location = result.get("geocode", {}).get("location")
            formatted_address = result.get("address", {}).get("formattedAddress")

            if not location or not formatted_address:
                return {"success": False, "reason": "MISSING_GEOCODE_DATA"}

            return {
                "success": True,
                "lat": location["latitude"],
                "lng": location["longitude"],
                "formatted_address": formatted_address,
                "has_issues": verdict.get('hasUnconfirmedComponents', False)
            }

        except httpx.HTTPStatusError as e:
            logger.error(f"HTTP error validating address '{address}': {e.response.status_code} - {e.response.text}")
            return {"success": False, "reason": "API_HTTP_ERROR"}
        except Exception as e:
            logger.error(f"Unexpected error validating address '{address}': {e}", exc_info=True)
            return {"success": False, "reason": "UNEXPECTED_ERROR"}
    
    async def calculate_distance_and_duration(self, customer_lat: float, customer_lng: float) -> Optional[Tuple[float, int]]:
        """
        Calculate driving distance and duration using Google Distance Matrix API
        
        Args:
            customer_lat: Customer's latitude
            customer_lng: Customer's longitude
            
        Returns:
            Tuple of (distance_km, duration_minutes) or None if failed
        """
        if not self.api_key:
            print("Google Maps API key not configured")
            return None
        
        url = "https://maps.googleapis.com/maps/api/distancematrix/json"
        
        origins = f"{self.restaurant_location['lat']},{self.restaurant_location['lng']}"
        destinations = f"{customer_lat},{customer_lng}"
        
        params = {
            "origins": origins,
            "destinations": destinations,
            "units": "metric",
            "mode": "driving",
            "language": "es",
            "region": "mx",
            "key": self.api_key
        }
        
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, params=params) as response:
                    result = await response.json()
                    
                    if result.get("status") == "OK":
                        rows = result.get("rows", [])
                        if rows and len(rows) > 0:
                            elements = rows[0].get("elements", [])
                            if elements and len(elements) > 0:
                                element = elements[0]
                                if element.get("status") == "OK":
                                    distance = element.get("distance", {})
                                    duration = element.get("duration", {})
                                    
                                    distance_km = distance.get("value", 0) / 1000  # Convert meters to km
                                    duration_minutes = duration.get("value", 0) / 60  # Convert seconds to minutes
                                    
                                    print(f"Distance Matrix: {distance_km:.1f}km, {duration_minutes:.0f}min")
                                    return distance_km, int(duration_minutes)
                    
                    print(f"Distance Matrix API failed: {result}")
                    return None
                    
        except Exception as e:
            print(f"Error calculating distance: {e}")
            return None
    
    
    
    async def calculate_delivery(self, lat: float, lng: float) -> Optional[DeliveryCalculation]:
        """
        Calculates distance, duration, and fee for a given, pre-validated lat/lng coordinate.
        """
        # Step 1: Calculate actual driving distance and duration.
        distance_result = await self.calculate_distance_and_duration(lat, lng)
        if not distance_result:
            print("Failed to calculate distance, cannot calculate delivery.")
            return None
        distance_km, driving_duration = distance_result

        # Step 2: Get the delivery info from PideDirecto.
        delivery_info = await get_delivery_estimate(lat, lng)
        if delivery_info is None:
            print("Failed to get delivery info, cannot complete calculation.")
            return None

        delivery_fee = delivery_info["cost"]
        pidedirecto_available = delivery_info["available"]
        
        # Step 3: For Rocket Pizza, use ONLY PideDirecto's verdict (no local 12km check)
        # For other restaurants, we could use local checks, but for now use PideDirecto
        
        # Log comparison between distance and PideDirecto's verdict
        print(f"🔍 [Zone Check - Rocket Pizza Uses PideDirecto Only]:")
        print(f"  - Distance calculated: {distance_km} km")
        print(f"  - PideDirecto delivery available: {pidedirecto_available}")
        print(f"  - PideDirecto delivery fee: ${delivery_fee}")
        if not pidedirecto_available:
            print(f"  - PideDirecto reason: {delivery_info['reason']}")

        return DeliveryCalculation(
            distance_km=round(distance_km, 1),
            delivery_fee=delivery_fee,
            estimated_time=driving_duration,
            is_within_zone=pidedirecto_available,  # Use PideDirecto's verdict for Rocket Pizza
            # The formatted_address and lat/lng are now handled by the calling function.
            formatted_address="",
            lat=lat,
            lng=lng,
            has_issues=False # This is handled in the validation step.
        )

async def reverse_geocode_location(latitude: float, longitude: float) -> Optional[Dict[str, Any]]:
    """
    Reverse geocode coordinates to get a formatted address
    
    Args:
        latitude: Location latitude
        longitude: Location longitude
        
    Returns:
        Dictionary with success status and formatted_address if successful
    """
    api_key = os.getenv("GOOGLE_MAPS_API_KEY")
    if not api_key:
        logger.error("Google Maps API key not configured for reverse geocoding")
        return {"success": False, "error": "API key not configured"}
    
    url = "https://maps.googleapis.com/maps/api/geocode/json"
    
    params = {
        "latlng": f"{latitude},{longitude}",
        "key": api_key,
        "language": "es",  # Spanish results
        "region": "mx"     # Mexico region
    }
    
    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
            data = response.json()
            
            if data["status"] == "OK" and data["results"]:
                # Get the most detailed address (usually the first result)
                formatted_address = data["results"][0]["formatted_address"]
                
                logger.info(f"Reverse geocoded {latitude},{longitude} -> {formatted_address}")
                
                return {
                    "success": True,
                    "formatted_address": formatted_address,
                    "latitude": latitude,
                    "longitude": longitude
                }
            else:
                logger.warning(f"Reverse geocoding failed: {data.get('status', 'Unknown error')}")
                return {"success": False, "error": data.get("status", "Unknown error")}
                
    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error during reverse geocoding: {e.response.status_code} - {e.response.text}")
        return {"success": False, "error": "HTTP error"}
    except Exception as e:
        logger.error(f"Unexpected error during reverse geocoding: {e}", exc_info=True)
        return {"success": False, "error": "Unexpected error"}


# Global instance
_maps_service = None

def get_maps_service() -> MapsService:
    """Get the global maps service instance"""
    global _maps_service
    if _maps_service is None:
        _maps_service = MapsService()
    return _maps_service