FROM python:3.12-slim

WORKDIR /app

# Copy requirements first for better caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create directory for SQLite database
RUN mkdir -p /data

# Expose the port
EXPOSE 8080

# Run the application directly
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"] 