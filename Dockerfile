# Dockerfile for Smart Bot v11.0
FROM python:3.11-slim

# Metadata
LABEL maintainer="Smart Bot v11.0"
LABEL version="11.0"
LABEL description="Hybrid AI-Enhanced Trading Bot"

# System dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    g++ \
    libpq-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user with host-matching UID
RUN groupadd -r -g 1000 botuser && useradd -r -u 1000 -g botuser botuser

# Working directory
WORKDIR /app

# Copy requirements first (for caching)
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create necessary directories
RUN mkdir -p logs data && \
    chown -R botuser:botuser /app && \
    chmod 755 /app/logs /app/data

# Switch to non-root user
USER botuser

# Environment variables
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1
ENV BINANCE_ENV=testnet

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD python healthcheck.py || exit 1

# Default command
CMD ["python", "main_v11.py"]