"""
phone_utils.py

Phone number normalization utilities using the phonenumbers library

Provides consistent phone number handling across all integrations:
- AWS: Integer format (no +)
- WhatsApp: E.164 format (with +)
- Wansoft: String format (no +)
"""

import phonenumbers
from typing import Union, Optional
from phonenumbers import NumberParseException


def normalize_phone_number(phone: Union[str, int], default_region: str = "MX") -> Optional[str]:
    """
    Sanitizes, validates, and normalizes a phone number to E.164 format.
    Handles legacy Mexican "+52 1" prefix based on the rule that no valid
    area code starts with '1'.

    Args:
        phone: Phone number in any format (string or int).
        default_region: Default region code for numbers without a country code.

    Returns:
        Normalized phone number in E.164 format (e.g., "+528342870544")
        or None if the number is fundamentally unparseable or invalid.
    """
        
    phone_str = str(phone).strip()
    if not phone_str:
        return None

    # --- Step 1: Pre-processing for legacy Mexican numbers ---
    temp_digits = ''.join(filter(str.isdigit, phone_str))
    
    # If the number starts with "521", it's legacy. Rebuild with '+'.
    if temp_digits.startswith("521"):
        # **BUG FIX:** Must rebuild with a '+' to make it a valid international format string.
        phone_str = f"+52{temp_digits[3:]}"
        
    # --- Attempt 1: Parse with the default_region hint (good for local numbers) ---
    try:
        parsed_number = phonenumbers.parse(phone_str, default_region)
        if phonenumbers.is_valid_number(parsed_number):
            return phonenumbers.format_number(parsed_number, phonenumbers.PhoneNumberFormat.E164)
    except NumberParseException:
        # This attempt failed, but we don't give up yet. We'll proceed to Attempt 2.
        pass

    # --- Attempt 2: Fallback for international numbers missing the '+' ---
    # This runs if Attempt 1 failed. We try again by forcing an international interpretation.
    # We only do this if the number doesn't already have a '+' and has enough digits.
    if not phone_str.lstrip().startswith('+') and len(temp_digits) >= 10:
        try:
            # Prepending '+' tells the library to ignore default_region and parse as E.164.
            parsed_number_retry = phonenumbers.parse(f"+{temp_digits}", None)
            if phonenumbers.is_valid_number(parsed_number_retry):
                return phonenumbers.format_number(parsed_number_retry, phonenumbers.PhoneNumberFormat.E164)
        except NumberParseException:
            # If this also fails, the number is likely truly invalid.
            pass

    # --- Final Failure ---
    print(f"⚠️ Warning: Could not validate '{phone}' as a valid phone number.")
    return None

# Example usage and testing
if __name__ == "__main__":
    # Test cases with REAL Mexican phone numbers
    test_phones = [
        # Mexican numbers
        "+52 834 287 0544",      # Real Mexican mobile
        "52 834 287 0544",       # With country code
        "52-834-287-0544",       # With dashes
        "(52) 834 287 0544",     # With parentheses
        "528342870544",          # Compact format
        528342870544,            # Integer format
        "834 287 0544",          # Mexican mobile (assumes +52)
        "811 605 6082",          # Another Mexican mobile
        "+52 1 834 287 0544",    # With "1" after country code (should remove)
        "52 1 834 287 0544",     # With "1" after country code (should remove)
        # US numbers
        "+1 650-253-0000",       # US Google HQ
        "1 650 253 0000",        # US with country code
        # UK numbers
        "+44 20 7031 3000",      # UK London number
        "44 20 7031 3000",       # UK with country code
    ]
    
    print("=== Phone Number Normalization Test ===")
    for phone in test_phones:
        try:
            normalized = normalize_phone_number(phone)
            
            # Handle None values gracefully
            normalized_str = str(normalized) if normalized is not None else "None"
            
            print(f"Input: {phone!r:20} | "
                  f"Normalized: {normalized_str:15}")
        except Exception as e:
            print(f"Input: {phone!r:20} | ERROR: {e}")
