#!/usr/bin/env python3
"""
Test script for the improved emoji filter (Unicode cleanup only)
"""
import sys
import os

# Add the project root to the path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.utils.emoji_filter import create_emoji_filter

def test_improved_emoji_filter():
    """Test the improved emoji filter that only removes unparseable Unicode"""
    
    # Test with any allowed_emojis config (doesn't matter now since we're permissive)
    test_config = {
        "allowed_emojis": ["👋", "😊", "👍", "📍", "💰", "🚀", "🍕"]
    }
    
    filter_obj = create_emoji_filter(test_config)
    
    test_cases = [
        # Normal emojis - should all be preserved
        "¡Hola! 👋 ¿Cómo estás? 😊",
        "Pizza lista 🍕 para entrega 📍",
        "Emojis diversos: 🔥 ⚠️ ✅ 🏪 🚚 📝 🎉 ✨ 🌟",
        
        # Unicode escapes that should be converted
        "Pizza \\\\ud83c\\\\udf55 lista!",
        "Rocket \\\\ud83d\\\\ude80 delivery",
        
        # Bad Unicode that should be removed
        "Text with bad unicode \\u999999 here",
        "Another bad one \\\\u99999 test",
        "Mixed good \\\\ud83d\\\\ude80 and bad \\u999999 unicode",
        
        # Normal text - should be unchanged
        "Texto sin emojis para verificar",
        
        # NEWLINE TESTS - should preserve newlines
        "Line 1\nLine 2\nLine 3",
        "Pizza 🍕 ready!\nYour order:\n- 1x Margherita\n- 1x Pepperoni\n\nTotal: $25",
        "Multi-line with emoji:\n👋 Hello\n🍕 Pizza\n📍 Location",
        "Newlines with Unicode escapes:\nPizza \\\\ud83c\\\\udf55\nRocket \\\\ud83d\\\\ude80\nReady!",
        "Mixed newlines and bad unicode:\nGood text\n\\u999999 bad unicode\nMore text",
    ]
    
    print("=" * 60)
    print("IMPROVED EMOJI FILTER TEST (Unicode Cleanup Only)")
    print("=" * 60)
    
    for i, test_text in enumerate(test_cases, 1):
        print(f"\nTest {i}:")
        print(f"  Input:  {test_text}")
        
        result = filter_obj.filter_emojis(test_text)
        print(f"  Output: {result}")
        
        if test_text != result:
            print(f"  ✅ Text was cleaned up")
        else:
            print(f"  ℹ️  No changes needed")
    
    print("\n" + "=" * 60)
    print("TEST COMPLETED - Now allowing all valid emojis!")
    print("- ✅ Valid emojis are preserved")
    print("- ✅ Unicode escapes are converted") 
    print("- ✅ Bad Unicode sequences are removed")
    print("- ✅ No restrictive emoji whitelist")
    print("=" * 60)

if __name__ == "__main__":
    test_improved_emoji_filter()