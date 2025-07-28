import os
import requests
import json
import asyncio
from typing import Dict, Any, Optional

# WhatsApp API configuration
WHATSAPP_API_URL = "https://graph.facebook.com/v23.0"
WHATSAPP_ACCESS_TOKEN: Optional[str] = os.getenv("WHATSAPP_ACCESS_TOKEN")

# # Print API configuration for debugging
# print(f"WhatsApp API Configuration:")
# print(f"API URL: {WHATSAPP_API_URL}")
# print(f"Phone Number ID: {WHATSAPP_PHONE_NUMBER_ID}")
# if WHATSAPP_ACCESS_TOKEN:
#     token_preview = f"{WHATSAPP_ACCESS_TOKEN[:5]}...{WHATSAPP_ACCESS_TOKEN[-5:]}" if len(WHATSAPP_ACCESS_TOKEN) > 10 else "***"
#     print(f"Access Token: {token_preview}")
# else:
#     print("Access Token: Not set")

# def send_message(to_phone_number: str, message_text: str) -> Dict[str, Any]:
#     """
#     Send a text message via WhatsApp Business API
    
#     Args:
#         to_phone_number: Recipient's phone number
#         message_text: Message content to send
        
#     Returns:
#         Dict with API response
#     """
#     print(f"Sending WhatsApp message to {to_phone_number}")
#     print(f"Message content: {message_text}")
    
#     url: str = f"{WHATSAPP_API_URL}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
#     print(f"WhatsApp API URL: {url}")
    
#     headers = {
#         "Content-Type": "application/json",
#         "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}"
#     }
    
#     data = {
#         "messaging_product": "whatsapp",
#         "to": to_phone_number,
#         "type": "text",
#         "text": {"body": message_text}
#     }
    
#     print(f"Request payload: {json.dumps(data)}")
    
#     try:
#         print("Sending request to WhatsApp API...")
#         response: requests.Response = requests.post(url, headers=headers, json=data)
#         print(f"WhatsApp API response status code: {response.status_code}")
        
#         response.raise_for_status()  # Raise exception for HTTP errors
        
#         response_data = response.json()
#         print(f"WhatsApp API response data: {json.dumps(response_data)}")
        
#         return response_data
#     except requests.exceptions.RequestException as e:
#         print(f"Error sending WhatsApp message: {e}")
#         print(f"Exception type: {type(e)}")
#         if hasattr(e, 'response') and e.response:
#             print(f"Response status code: {e.response.status_code}")
#             try:
#                 print(f"Response content: {e.response.content.decode('utf-8')}")
#             except:
#                 print(f"Raw response content: {e.response.content}")
        
#         return {"error": str(e)}

# def send_template_message(
#     to_phone_number: str, 
#     template_name: str,
#     language_code: str = "es",
#     components: Optional[Dict] = None
# ) -> Dict[str, Any]:
#     """
#     Send a template message via WhatsApp Business API
    
#     Args:
#         to_phone_number: Recipient's phone number
#         template_name: Name of the pre-approved template
#         language_code: Language code (default: "es" for Spanish)
#         components: Template components (header, body, buttons)
        
#     Returns:
#         Dict with API response
#     """
#     url: str = f"{WHATSAPP_API_URL}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    
#     headers = {
#         "Content-Type": "application/json",
#         "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}"
#     }
    
#     data = {
#         "messaging_product": "whatsapp",
#         "to": to_phone_number,
#         "type": "template",
#         "template": {
#             "name": template_name,
#             "language": {
#                 "code": language_code
#             }
#         }
#     }
    
#     # Add components if provided
#     if components:
#         data["template"]["components"] = components  # type: ignore
    
#     try:
#         response: requests.Response = requests.post(url, headers=headers, json=data)
#         response.raise_for_status()
#         return response.json()
#     except requests.exceptions.RequestException as e:
#         print(f"Error sending WhatsApp template message: {e}")
#         return {"error": str(e)}

# def send_image_message(
#     to_phone_number: str,
#     image_url: str,
#     caption: Optional[str] = None
# ) -> Dict[str, Any]:
#     """
#     Send an image message via WhatsApp Business API
    
#     Args:
#         to_phone_number: Recipient's phone number
#         image_url: URL of the image to send
#         caption: Optional caption for the image
        
#     Returns:
#         Dict with API response
#     """
#     url: str = f"{WHATSAPP_API_URL}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    
#     headers = {
#         "Content-Type": "application/json",
#         "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}"
#     }
    
#     data = {
#         "messaging_product": "whatsapp",
#         "to": to_phone_number,
#         "type": "image",
#         "image": {
#             "link": image_url
#         }
#     }
    
#     # Add caption if provided
#     if caption:
#         data["image"]["caption"] = caption  # type: ignore
    
#     try:
#         response: requests.Response = requests.post(url, headers=headers, json=data)
#         response.raise_for_status()
#         return response.json()
#     except requests.exceptions.RequestException as e:
#         print(f"Error sending WhatsApp image message: {e}")
#         return {"error": str(e)} 

def mark_read_and_typing(phone_number_id: str, message_id: str) -> Dict[str, Any]:
    """
    Mark an incoming message as read and display typing indicator.
    
    Uses the official WhatsApp Business API format to send both
    read receipt (blue double-check) and typing indicator ("escribiendo...")
    in a single request.
    
    Works with any phone_number_id - multi-restaurant compatible.
    """
    url: str = f"{WHATSAPP_API_URL}/{phone_number_id}/messages"

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}"
    }

    # Mark message as read and show typing indicator
    read_data = {
        "messaging_product": "whatsapp",
        "status": "read",
        "message_id": message_id,
        "typing_indicator": {
            "type": "text"
        }
    }

    try:
        # Send read receipt
        response: requests.Response = requests.post(url, headers=headers, json=read_data)
        response.raise_for_status()
        return response.json()
        
    except requests.exceptions.RequestException as e:
        print(f"Error sending read receipt and typing indicator: {e}")
        return {"error": str(e)} 