#!/bin/bash
set -e

echo "🚀 Starting Multi-Restaurant WhatsApp OrderBot..."
echo "Environment variables:"
echo "PORT: $PORT"
echo "USE_WEBHOOK_V3: $USE_WEBHOOK_V3"
echo "USE_WHATSAPP_AGENT_V2: $USE_WHATSAPP_AGENT_V2"
echo "USE_BAML: $USE_BAML"
echo "GROQ_API_KEY set: $(if [ -n "$GROQ_API_KEY" ]; then echo "Yes"; else echo "No"; fi)"
echo "WHATSAPP_ACCESS_TOKEN set: $(if [ -n "$WHATSAPP_ACCESS_TOKEN" ]; then echo "Yes"; else echo "No"; fi)"
echo "WHATSAPP_VERIFY_TOKEN set: $(if [ -n "$WHATSAPP_VERIFY_TOKEN" ]; then echo "Yes"; else echo "No"; fi)"
echo "ENVIRONMENT set: $(if [ -n "$ENVIRONMENT" ]; then echo "Yes"; else echo "No"; fi)"

echo "🏢 Starting multi-restaurant WhatsApp bot with voice agent patterns..."

# Create database and data directories
#mkdir -p /data
#mkdir -p /data/orders

# If BAML is enabled, ensure client is generated
if [ "${USE_BAML}" = "true" ]; then
  if [ ! -d "baml_client" ]; then
    echo "🧩 USE_BAML is true and baml_client/ not found. Attempting to generate..."
    if command -v baml-cli >/dev/null 2>&1; then
      baml-cli generate --from baml_src || echo "⚠️ baml-cli generate failed. Falling back to non-BAML path."
    else
      echo "⚠️ baml-cli not installed. Install with 'pipx install baml-cli' or 'pip install baml-cli'."
    fi
  fi
fi

# Check restaurant configuration
echo "🏢 Checking restaurant configuration..."
python3 -c "
import json
import os

config_path = 'config/restaurants.json'
if os.path.exists(config_path):
    with open(config_path, 'r') as f:
        config = json.load(f)
    
    restaurants = config.get('restaurants', {})
    print(f'✅ Found {len(restaurants)} configured restaurants:')
    for phone_id, restaurant in restaurants.items():
        print(f'  - {restaurant[\"name\"]} ({phone_id})')
else:
    print('⚠️ Restaurant configuration not found!')
"

echo "🌐 Starting server on port ${PORT:-8080}..."

# Export environment variables
export GROQ_API_KEY="${GROQ_API_KEY:-}"
export WHATSAPP_ACCESS_TOKEN="${WHATSAPP_ACCESS_TOKEN:-}"
export WHATSAPP_VERIFY_TOKEN="${WHATSAPP_VERIFY_TOKEN:-}"
export USE_WEBHOOK_V3="${USE_WEBHOOK_V3:-true}"
export USE_WHATSAPP_AGENT_V2="${USE_WHATSAPP_AGENT_V2:-true}"
export USE_BAML="${USE_BAML:-false}"
export ENVIRONMENT="${ENVIRONMENT:-prod}"

exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} 