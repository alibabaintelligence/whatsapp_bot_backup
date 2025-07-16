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

# Make startup script executable
RUN chmod +x start.sh

# Expose the port
EXPOSE 8080

# Run the application using the startup script
CMD ["./start.sh"] 