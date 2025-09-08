FROM python:3.12-alpine

WORKDIR /app

# Install system dependencies
RUN apk add --no-cache \
    gcc \
    musl-dev \
    libffi-dev \
    openssl-dev

# Copy requirements first for better caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy only necessary application files (avoiding potential permission issues)
COPY app/ ./app/
COPY baml_src/ ./baml_src/
COPY config/ ./config/

# Create directory for SQLite database
RUN mkdir -p /data

# Set proper permissions and ownership
RUN chmod -R 755 /app && \
    chown -R root:root /app

# Expose the port
EXPOSE 8080

# Run the application directly
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"] 