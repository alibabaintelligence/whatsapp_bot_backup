#!/bin/bash
set -e

echo "🚀 Starting Multi-Restaurant WhatsApp OrderBot..."
echo "Environment variables:"
echo "DATABASE_URL: $DATABASE_URL"
echo "PORT: $PORT"
echo "USE_WEBHOOK_V3: $USE_WEBHOOK_V3"
echo "USE_WHATSAPP_AGENT_V2: $USE_WHATSAPP_AGENT_V2"
echo "GROQ_API_KEY set: $(if [ -n "$GROQ_API_KEY" ]; then echo "Yes"; else echo "No"; fi)"
echo "WHATSAPP_ACCESS_TOKEN set: $(if [ -n "$WHATSAPP_ACCESS_TOKEN" ]; then echo "Yes"; else echo "No"; fi)"
echo "WHATSAPP_VERIFY_TOKEN set: $(if [ -n "$WHATSAPP_VERIFY_TOKEN" ]; then echo "Yes"; else echo "No"; fi)"

echo "🏢 Starting multi-restaurant WhatsApp bot with voice agent patterns..."

# Create database and data directories
mkdir -p /data
mkdir -p /data/orders

# Initialize SQLite database with basic tables if needed
echo "🗄️ Initializing database..."
python3 -c "
import sqlite3
import os

db_path = '/data/orderbot.db'
conn = sqlite3.connect(db_path)
cursor = conn.cursor()

# Create basic tables if they don't exist
cursor.execute('''
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY,
        phone_number TEXT UNIQUE,
        name TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
''')

cursor.execute('''
    CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY,
        order_id TEXT UNIQUE,
        user_id INTEGER,
        restaurant_id TEXT,
        total_amount REAL,
        status TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users (id)
    )
''')

conn.commit()
conn.close()
print('✅ Database initialized')
"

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

exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} 