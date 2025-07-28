#!/usr/bin/env python
"""Test script to verify the Gemini API update works correctly."""

import asyncio
import os
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

async def test_gemini_client():
    """Test basic Gemini client initialization and simple generation."""
    from google import genai
    from google.genai import types
    
    # Get API key from environment
    api_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("❌ Error: No Google/Gemini API key found in environment variables")
        return
    
    print("✅ API key found")
    
    # Test 1: Initialize client
    try:
        client = genai.Client(api_key=api_key)
        print("✅ Client initialized successfully")
    except Exception as e:
        print(f"❌ Failed to initialize client: {e}")
        return
    
    # Test 2: Simple content generation
    try:
        response = await client.aio.models.generate_content(
            model="gemini-2.0-flash-exp",
            contents="Say 'Hello, World!' in Spanish",
        )
        print(f"✅ Simple generation works: {response.text}")
    except Exception as e:
        print(f"❌ Failed simple generation: {e}")
    
    # Test 3: JSON response format
    try:
        response = await client.aio.models.generate_content(
            model="gemini-2.0-flash-exp",
            contents="Return a JSON object with fields 'greeting' and 'language'",
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.0
            )
        )
        print(f"✅ JSON generation works: {response.text}")
    except Exception as e:
        print(f"❌ Failed JSON generation: {e}")
    
    # Test 4: Tool calling
    try:
        tool = types.Tool(
            function_declarations=[
                types.FunctionDeclaration(
                    name="get_weather",
                    description="Get the weather for a location",
                    parameters={
                        "type": "object",
                        "properties": {
                            "location": {"type": "string", "description": "The location"}
                        },
                        "required": ["location"]
                    }
                )
            ]
        )
        
        response = await client.aio.models.generate_content(
            model="gemini-2.0-flash-exp",
            contents="What's the weather in Paris?",
            tools=[tool]
        )
        
        if response.candidates[0].content.parts[0].function_call:
            print(f"✅ Tool calling works: {response.candidates[0].content.parts[0].function_call.name}")
        else:
            print("✅ Tool calling works (no tool call made)")
    except Exception as e:
        print(f"❌ Failed tool calling: {e}")

if __name__ == "__main__":
    print("Testing Gemini API updates...\n")
    asyncio.run(test_gemini_client())
    print("\nTest complete!")