FROM python:3.12-slim

WORKDIR /app

# Copy requirements first for better caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create directory for SQLite database
RUN mkdir -p /data
ENV DATABASE_URL=sqlite:////data/orderbot.db

# Initialize database
RUN python3 -c "import sqlite3; conn = sqlite3.connect('/data/orderbot.db'); cursor = conn.cursor(); cursor.execute('CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, phone_number TEXT UNIQUE, name TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)'); cursor.execute('CREATE TABLE IF NOT EXISTS orders (id INTEGER PRIMARY KEY, order_id TEXT UNIQUE, user_id INTEGER, restaurant_id TEXT, total_amount REAL, status TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)'); conn.commit(); conn.close()"

# Expose the port
EXPOSE 8080

# Run the application directly
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"] 