#!/usr/bin/env python3
"""
Interactive test script to simulate user ordering and see Google Maps responses
"""
import asyncio
import os
import sys
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Add app to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.services.maps_service import get_maps_service


async def interactive_address_test():
    """Simulate user entering addresses and see what happens"""
    
    maps_service = get_maps_service()
    
    print("🍕 ROCKET PIZZA - ADDRESS VALIDATION SIMULATOR")
    print("=" * 60)
    print("Type 'exit' to quit")
    print("=" * 60)
    
    while True:
        print("\n📍 Enter delivery address (as a user would):")
        user_input = input("> ").strip()
        
        if user_input.lower() == 'exit':
            break
            
        print(f"\n[USER TYPED]: '{user_input}'")
        print("\n🔍 VALIDATING ADDRESS...")
        print("-" * 40)
        
        try:
            # Step 1: Validate address
            validation_result = await maps_service.validate_address(user_input)
            
            print("GOOGLE MAPS RAW RESULT: ")
            print(f"{validation_result}")
            print("\n")
            print("\n")
            
            print("\n📊 GOOGLE MAPS VALIDATION RESULT:")
            print(f"Success: {validation_result.get('success')}")
            
            if validation_result.get('success'):
                print(f"✅ Formatted Address: {validation_result['formatted_address']}")
                print(f"   Lat: {validation_result['lat']}")
                print(f"   Lng: {validation_result['lng']}")
                if 'place_id' in validation_result:
                    print(f"   Place ID: {validation_result['place_id']}")
                if validation_result.get('has_issues'):
                    print(f"   ⚠️  Has Issues: True (Google has some uncertainty about this address)")
                
                # Step 2: Calculate delivery
                print("\n📏 CALCULATING DELIVERY...")
                delivery_calc = await maps_service.calculate_delivery(
                    validation_result['lat'], 
                    validation_result['lng']
                )
                
                if delivery_calc:
                    print(f"\n📦 DELIVERY CALCULATION:")
                    print(f"   Distance from restaurant: {delivery_calc.distance_km} km")
                    print(f"   Delivery fee: ${delivery_calc.delivery_fee}")
                    print(f"   Estimated time: {delivery_calc.estimated_time} minutes")
                    print(f"   Within delivery zone: {'YES ✅' if delivery_calc.is_within_zone else 'NO ❌'}")
                    
                    if delivery_calc.is_within_zone:
                        print(f"\n💾 WHAT GETS SAVED TO CALL_STATE:")
                        print(f"   delivery_address: '{validation_result['formatted_address']}'")
                        print(f"   formatted_address: '{validation_result['formatted_address']}'")
                        print(f"   delivery_lat: {validation_result['lat']}")
                        print(f"   delivery_lng: {validation_result['lng']}")
                        print(f"   delivery_distance_km: {delivery_calc.distance_km}")
                        print(f"   delivery_fee: {delivery_calc.delivery_fee}")
                        print(f"   distance_time_minutes: {delivery_calc.estimated_time}")
                        
                        print(f"\n💬 BOT WOULD RESPOND:")
                        print(f"   '¡Perfecto! He confirmado tu dirección:'")
                        print(f"   '📍 {validation_result['formatted_address']}'")
                        print(f"   '📏 Distancia: {delivery_calc.distance_km} km'")
                        print(f"   '🚚 Costo de envío: ${delivery_calc.delivery_fee:.2f}'")
                        print(f"   '⏰ Tiempo estimado: {delivery_calc.estimated_time} minutos'")
                    else:
                        print(f"\n❌ ADDRESS OUT OF DELIVERY ZONE!")
                        print(f"   Bot would say: 'Lo siento, tu dirección está fuera de nuestra zona de entrega. La distancia es {delivery_calc.distance_km} km.'")
                else:
                    print("\n❌ Could not calculate delivery distance")
                    
            else:
                print(f"❌ Validation failed!")
                print(f"   Reason: {validation_result.get('reason', 'Unknown')}")
                
                if validation_result.get('reason') == 'NOT_A_SPECIFIC_BUILDING':
                    print(f"\n💬 BOT WOULD RESPOND:")
                    print(f"   'No pude encontrar un edificio o casa específica para la dirección '{user_input}'.")
                    if validation_result.get('suggestion'):
                        print(f"   Google Maps sugiere que podría ser '{validation_result['suggestion']}'.")
                        print(f"   ¿Puedes confirmar o proporcionar más detalles?'")
                    else:
                        print(f"   ¿Puedes intentar con una dirección más detallada?'")
                else:
                    print(f"\n💬 BOT WOULD RESPOND:")
                    print(f"   'No pude validar la dirección '{user_input}'.")
                    print(f"   Por favor, asegúrate de que esté en el formato 'Calle Número, Colonia, Municipio'.'")
                    
        except Exception as e:
            print(f"\n❌ ERROR: {e}")
            print("This is what would happen if the API fails")
            
        print("\n" + "=" * 60)


async def show_delivery_zones():
    """Show the delivery zone configuration"""
    print("\n📍 DELIVERY ZONE CONFIGURATION:")
    print("   Restaurant location: 25.6175112, -100.278095")
    print("   Max delivery distance: 12 km")


if __name__ == "__main__":
    print("Starting interactive address test...\n")
    asyncio.run(show_delivery_zones())
    asyncio.run(interactive_address_test())