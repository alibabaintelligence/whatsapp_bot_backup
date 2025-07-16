#!/bin/bash
set -e

echo "🚀 Starting WhatsApp OrderBot (VAPI Architecture)..."
echo "Environment variables:"
echo "DATABASE_URL: $DATABASE_URL"
echo "PORT: $PORT"
echo "OPENAI_API_KEY set: $(if [ -n "$OPENAI_API_KEY" ]; then echo "Yes"; else echo "No"; fi)"
echo "WHATSAPP_PHONE_NUMBER_ID set: $(if [ -n "$WHATSAPP_PHONE_NUMBER_ID" ]; then echo "Yes"; else echo "No"; fi)"
echo "WHATSAPP_ACCESS_TOKEN set: $(if [ -n "$WHATSAPP_ACCESS_TOKEN" ]; then echo "Yes"; else echo "No"; fi)"
echo "WHATSAPP_VERIFY_TOKEN set: $(if [ -n "$WHATSAPP_VERIFY_TOKEN" ]; then echo "Yes"; else echo "No"; fi)"
echo "GOOGLE_APPLICATION_CREDENTIALS set: $(if [ -n "$GOOGLE_APPLICATION_CREDENTIALS" ]; then echo "Yes (Firebase)"; else echo "No (SQLite fallback)"; fi)"

echo "💬 Starting WhatsApp bot with VAPI-adapted NLU processor..."

# Create database directory if it doesn't exist
mkdir -p /data

# Populate the database with menu items if it's empty
echo "🗄️ Checking if database needs to be populated..."
python3 -c "
import os
import sqlite3
import json

# Check if database exists and has menu items
db_path = '/data/orderbot.db'
menu_json_path = 'menu.json'

# Create connection
conn = sqlite3.connect(db_path)
cursor = conn.cursor()

# Create tables if they don't exist
cursor.execute('''
CREATE TABLE IF NOT EXISTS menu_items (
    id INTEGER PRIMARY KEY,
    name TEXT,
    description TEXT,
    price REAL,
    category TEXT,
    available INTEGER DEFAULT 1
)
''')

# Check if menu items exist
cursor.execute('SELECT COUNT(*) FROM menu_items')
count = cursor.fetchone()[0]

if count == 0:
    print('📦 Database is empty, populating with menu items...')
    
    # Load menu from JSON file
    if os.path.exists(menu_json_path):
        with open(menu_json_path, 'r', encoding='utf-8') as f:
            menu_data = json.load(f)
        
        # Get the items array from the nested structure
        items = menu_data.get('items', [])
        
        # Insert menu items
        for item in items:
            cursor.execute('''
                INSERT INTO menu_items (name, description, price, category, available)
                VALUES (?, ?, ?, ?, ?)
            ''', (item['name'], item['description'], item['price'], item['category'], 1))
        
        conn.commit()
        print(f'✅ Inserted {len(items)} menu items')
    else:
        print('⚠️ menu.json not found, creating default menu items...')
        default_items = [
            ('Taco de Carne Asada', 'Taco con carne asada', 25.0, 'Tacos'),
            ('Taco de Pollo', 'Taco con pollo', 22.0, 'Tacos'),
            ('Burrito de Carne', 'Burrito con carne y frijoles', 85.0, 'Burritos'),
            ('Sope de Pollo', 'Sope con pollo', 35.0, 'Sopes'),
            ('Agua de Horchata', 'Bebida de arroz', 30.0, 'Bebidas')
        ]
        
        for item in default_items:
            cursor.execute('''
                INSERT INTO menu_items (name, description, price, category, available)
                VALUES (?, ?, ?, ?, ?)
            ''', (*item, 1))
        
        conn.commit()
        print(f'✅ Inserted {len(default_items)} default menu items')
else:
    print(f'✅ Database already has {count} menu items')

conn.close()
"

echo "🌐 Starting server on port $PORT..."

# VAPI Environment Configuration
export GROQ_API_KEY="${GROQ_API_KEY:-}"
export WHATSAPP_ACCESS_TOKEN="${WHATSAPP_ACCESS_TOKEN:-}"
export WHATSAPP_PHONE_NUMBER_ID="${WHATSAPP_PHONE_NUMBER_ID:-}"
export WHATSAPP_VERIFY_TOKEN="${WHATSAPP_VERIFY_TOKEN:-}"

# Firebase Configuration  
export GOOGLE_APPLICATION_CREDENTIALS="${GOOGLE_APPLICATION_CREDENTIALS:-}"

exec uvicorn app.main:app --host 0.0.0.0 --port $PORT 