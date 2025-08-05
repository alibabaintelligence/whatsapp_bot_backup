"""
Emoji filtering utility to ensure only allowed emojis are used in responses,
even when LLMs generate Unicode codes or other emoji representations.
"""
import re
import unicodedata
from typing import List, Set


class EmojiFilter:
    """Handles emoji filtering and normalization for restaurant responses."""
    
    def __init__(self, allowed_emojis: List[str]):
        """
        Initialize the emoji filter with a list of allowed emojis.
        
        Args:
            allowed_emojis: List of emoji strings that are allowed
        """
        self.allowed_emojis = set(allowed_emojis)
        self.allowed_unicode_codes = self._get_unicode_codes(allowed_emojis)
        
        # Create patterns for detection
        self._unicode_pattern = re.compile(r'\\u[0-9a-fA-F]{4,8}')
        self._unicode_escape_pattern = re.compile(r'\\ud83c\\u[0-9a-fA-F]{4}|\\ud83d\\u[0-9a-fA-F]{4}|\\ud83e\\u[0-9a-fA-F]{4}')
        
        # Emoji regex pattern (matches most emojis)
        self._emoji_pattern = re.compile(
            r'[\U0001F600-\U0001F64F]|'  # emoticons
            r'[\U0001F300-\U0001F5FF]|'  # symbols & pictographs
            r'[\U0001F680-\U0001F6FF]|'  # transport & map symbols
            r'[\U0001F1E0-\U0001F1FF]|'  # flags (iOS)
            r'[\U00002702-\U000027B0]|'  # dingbats
            r'[\U000024C2-\U0001F251]'   # enclosed characters
        )
    
    def _get_unicode_codes(self, emojis: List[str]) -> Set[str]:
        """Get Unicode code points for allowed emojis."""
        codes = set()
        for emoji in emojis:
            # Get the Unicode code point(s) for each emoji
            for char in emoji:
                codes.add(f"U+{ord(char):04X}")
                codes.add(f"\\u{ord(char):04x}")
                codes.add(f"\\U{ord(char):08x}")
        return codes
    
    def normalize_unicode_escapes(self, text: str) -> str:
        """
        Convert Unicode escape sequences back to actual emoji characters.
        
        Args:
            text: Text that might contain Unicode escapes like \\ud83c\\udf55
            
        Returns:
            Text with Unicode escapes converted to actual characters
        """
        try:
            # Create mappings for common emoji Unicode sequences
            emoji_unicode_map = {
                # Common emojis from allowed lists
                '\\ud83d\\ude80': '🚀',  # rocket
                '\\\\ud83d\\\\ude80': '🚀',  # rocket (double escaped)
                '\\ud83c\\udf55': '🍕',  # pizza
                '\\\\ud83c\\\\udf55': '🍕',  # pizza (double escaped)
                '\\ud83d\\udc4b': '👋',  # waving hand
                '\\\\ud83d\\\\udc4b': '👋',  # waving hand (double escaped)
                '\\ud83d\\ude0a': '😊',  # smiling face
                '\\\\ud83d\\\\ude0a': '😊',  # smiling face (double escaped)
                '\\ud83d\\udc4d': '👍',  # thumbs up
                '\\\\ud83d\\\\udc4d': '👍',  # thumbs up (double escaped)
                '\\ud83d\\udccd': '📍',  # round pushpin
                '\\\\ud83d\\\\udccd': '📍',  # round pushpin (double escaped)
                '\\ud83d\\udcb0': '💰',  # money bag
                '\\\\ud83d\\\\udcb0': '💰',  # money bag (double escaped)
                '\\ud83e\\udd5f': '🥟',  # dumpling
                '\\\\ud83e\\\\udd5f': '🥟',  # dumpling (double escaped)
            }
            
            # Apply direct emoji mappings first
            for unicode_seq, emoji in emoji_unicode_map.items():
                text = text.replace(unicode_seq, emoji)
            
            # Handle any remaining Unicode escape patterns
            # Pattern 1: Double backslash escapes like \\\\uXXXX
            double_escape_pattern = re.compile(r'\\\\u([0-9a-fA-F]{4})')
            def handle_double_escape(match):
                try:
                    return chr(int(match.group(1), 16))
                except (ValueError, OverflowError):
                    return match.group(0)
            text = double_escape_pattern.sub(handle_double_escape, text)
            
            # Pattern 2: Single backslash escapes like \\uXXXX
            single_escape_pattern = re.compile(r'\\u([0-9a-fA-F]{4})')
            def handle_single_escape(match):
                try:
                    return chr(int(match.group(1), 16))
                except (ValueError, OverflowError):
                    return match.group(0)
            text = single_escape_pattern.sub(handle_single_escape, text)
            
            # Pattern 3: Try Python's built-in unicode_escape decoder as fallback
            try:
                if '\\' in text:
                    text = text.encode('utf-8').decode('unicode_escape')
            except (UnicodeDecodeError, UnicodeError):
                # If that fails, leave text as is
                pass
                
        except Exception as e:
            print(f"Warning: Failed to normalize Unicode escapes: {e}")
            
        return text
    
    def filter_emojis(self, text: str) -> str:
        """
        Normalize Unicode escapes and remove only emojis that can't be properly parsed.
        This prevents users from seeing ugly Unicode codes like \\uXXXX while allowing all valid emojis.
        
        Args:
            text: Text that might contain emojis or Unicode escapes
            
        Returns:
            Text with normalized emojis and unparseable Unicode removed
        """
        # First, try to normalize Unicode escapes
        normalized_text = self.normalize_unicode_escapes(text)
        
        # Remove malformed Unicode escape sequences that couldn't be normalized
        # Focus on patterns that are clearly malformed (too many digits, invalid ranges)
        malformed_patterns = [
            r'\\u[0-9a-fA-F]{5,}',     # \uXXXXX+ (5+ hex digits - invalid for Unicode)
            r'\\\\u[0-9a-fA-F]{5,}',   # \\uXXXXX+ (5+ hex digits - invalid)
            r'\\U[0-9a-fA-F]{9,}',     # \UXXXXXXXXX+ (9+ hex digits - invalid for Unicode)
            r'\\\\U[0-9a-fA-F]{9,}',   # \\UXXXXXXXXX+ (9+ hex digits - invalid)
            r'\\x[0-9a-fA-F]{3,}',     # \xXXX+ (3+ hex digits - invalid for byte escapes)
        ]
        
        # Remove malformed Unicode sequences
        for pattern in malformed_patterns:
            normalized_text = re.sub(pattern, '', normalized_text)
        
        # Clean up any characters that were malformed during Unicode parsing
        # This catches cases where partial Unicode sequences created weird characters
        # Look for characters that are clearly from malformed Unicode (CJK ideographs in unexpected contexts)
        if '香' in normalized_text and 'hong' not in normalized_text.lower() and '香港' not in normalized_text:
            # Remove isolated CJK characters that likely came from malformed Unicode
            normalized_text = re.sub(r'香\d*', '', normalized_text)
        
        # Clean up any double spaces left by removed sequences (but preserve newlines)
        normalized_text = re.sub(r'[ \t]+', ' ', normalized_text).strip()
        
        return normalized_text
    
    def has_disallowed_emojis(self, text: str) -> bool:
        """
        Check if text contains any emojis that are not in the allowed list.
        
        Args:
            text: Text to check
            
        Returns:
            True if text contains disallowed emojis
        """
        # First normalize any Unicode escapes
        normalized_text = self.normalize_unicode_escapes(text)
        
        # Find all emojis in the text
        found_emojis = self._emoji_pattern.findall(normalized_text)
        
        # Check if any found emoji is not in allowed list
        for emoji in found_emojis:
            if emoji not in self.allowed_emojis:
                return True
        
        return False
    
    def get_emoji_summary(self, text: str) -> dict:
        """
        Get a summary of emojis found in the text.
        
        Args:
            text: Text to analyze
            
        Returns:
            Dictionary with emoji analysis
        """
        normalized_text = self.normalize_unicode_escapes(text)
        found_emojis = self._emoji_pattern.findall(normalized_text)
        
        allowed_found = [e for e in found_emojis if e in self.allowed_emojis]
        disallowed_found = [e for e in found_emojis if e not in self.allowed_emojis]
        
        return {
            "total_emojis": len(found_emojis),
            "allowed_emojis": allowed_found,
            "disallowed_emojis": disallowed_found,
            "has_disallowed": len(disallowed_found) > 0
        }


def create_emoji_filter(restaurant_config: dict) -> EmojiFilter:
    """
    Create an emoji filter instance for a restaurant.
    
    Args:
        restaurant_config: Restaurant configuration dictionary
        
    Returns:
        EmojiFilter instance configured for the restaurant
    """
    # For backward compatibility, check both promoted_emojis and allowed_emojis
    promoted_emojis = restaurant_config.get("promoted_emojis", 
                                           restaurant_config.get("allowed_emojis", ["👋", "😊", "👍", "📍", "💰"]))
    return EmojiFilter(promoted_emojis)


# Example usage and testing
if __name__ == "__main__":
    # Test the emoji filter
    test_emojis = ["👋", "😊", "👍", "📍", "💰", "🚀", "🍕"]
    filter_obj = EmojiFilter(test_emojis)
    
    # Test cases
    test_cases = [
        "¡Hola! 👋 ¿Cómo estás? 😊",
        "Pizza lista 🍕 para entrega 📍",
        "\\ud83c\\udf55 Unicode pizza!",  # Unicode escape
        "¡Genial! 👍 Tu pedido está listo 🚀",
        "❌ Este emoji no está permitido 🔥",  # Contains disallowed emoji
    ]
    
    for test_text in test_cases:
        print(f"Original: {test_text}")
        print(f"Filtered: {filter_obj.filter_emojis(test_text)}")
        print(f"Summary: {filter_obj.get_emoji_summary(test_text)}")
        print("---")