from typing import Optional, Literal, TypedDict
import os
import httpx

WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN")
ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", None)
ADMIN_API_ENDPOINT = os.getenv("ADMIN_API_ENDPOINT", None)

def get_business_phone_number(s: Optional[str]) -> Optional[str]:
    try:
        if s is None: return None
        country_code = ""
        for char in s:
            if char == "+": continue
            if char == " ": break

            country_code = country_code + char
        
        phone = ""
        for char in s[::-1]:
            if char == " ": continue

            phone = phone + char

            if len(phone) == 10: break

        return f"{country_code}{phone[::-1]}"
    except:
        return None


def get_customer_phone_number(s: str) -> Optional[str]:
    try:
        if s is None: return None
        all_numbers = ""
        for char in s:
            if char == " ": continue
            if char == "+": continue
            all_numbers = all_numbers + char
        
        phone_10_digits = all_numbers[::-1][0:10][::-1]
        country_code = all_numbers[:-10]

        if len(all_numbers) == 13 and all_numbers.startswith("521"):
            country_code = country_code[:-1]

        return country_code, phone_10_digits
    except:
        return None


async def get_display_phone_number(phone_number_id: str) -> Optional[str]:
    """Get display_phone_number using specific phone number ID"""
    url = f"https://graph.facebook.com/v21.0/{phone_number_id}?fields=display_phone_number&access_token={WHATSAPP_ACCESS_TOKEN}"
        
    headers = {
        "Content-Type": "application/json"
    }
    
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(url, headers=headers)
            
            if response.status_code == 200:
                parsed_res = response.json()
                # {
                #     "display_phone_number": ...,
                #     "id": ...
                # }
                return get_business_phone_number(parsed_res.get("display_phone_number", None))

            else:
                print(f"❌ Get display_phone_number failed ({response.status_code}): {response.text}")
                return None
                
    except Exception as e:
        print(f"❌ Exception get display_phone_number: {e}")
        return None


async def send_msg(payload: dict):
    """Get display_phone_number using specific phone number ID"""        
    headers = {
        "Content-Type": "application/json"
    }
    
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(ADMIN_API_ENDPOINT, json=payload, headers=headers)
            
            if response.status_code == 200:
                parsed_res = response.json()
                return parsed_res

            else:
                print(f"❌ Post send_msg failed ({response.status_code}): {response.text}")
                return None
                
    except Exception as e:
        print(f"❌ Exception post send_msg: {e}")
        return None


class Log(TypedDict):
    type: Literal["error", "info", "system"]
    title: str
    body: Optional[str]


async def send_msg_to_admin_portal(
    phone_number_id: str,
    customer_phone_number: str,
    msg_inception: Literal["ai", "customer"],
    msg_text: str,
    logs: list[Log] = []
):
    try:
        """Send msg to admin portal"""
        if ADMIN_API_KEY is None:
            print("[ERROR]: No ADMIN_API_KEY")
            return
        if ADMIN_API_ENDPOINT is None:
            print("[ERROR]: No ADMIN_API_ENDPOINT")
            return

        business_phone_number = await get_display_phone_number(phone_number_id)
        if business_phone_number is None:
            return

        customer_phone_country_code, customer_phone_number = get_customer_phone_number(customer_phone_number)
        if customer_phone_country_code is None:
            return

        print(f"[LOG]: business_phone_number: {business_phone_number}")

        payload = {
            "customer_phone_country_code": customer_phone_country_code,
            "customer_phone_number": customer_phone_number,
            "business_full_phone_number": business_phone_number,
            "msg_text": msg_text,
            "msg_inception": msg_inception,
            "logs": logs,
            "key": ADMIN_API_KEY
        }

        response = await send_msg(payload)
        print("[LOG]: send_msg_to_admin_portal")
        print(response)
    except:
        pass
