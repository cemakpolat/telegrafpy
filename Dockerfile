# Multi-stage build for TelegrafPy
FROM python:3.11-slim as builder

# Set working directory
WORKDIR /app

# Install build dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    g++ \
    make \
    libssl-dev \
    libffi-dev \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements and install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

# Production stage
FROM python:3.11-slim

# Set working directory
WORKDIR /app

# Install runtime dependencies
RUN apt-get update && apt-get install -y \
    curl \
    iputils-ping \
    dumb-init \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r telegrafpy \
    && useradd -r -g telegrafpy telegrafpy

# Copy Python packages from builder
COPY --from=builder /root/.local /home/telegrafpy/.local

# Copy application code
COPY . .

# Create necessary directories and set permissions
RUN mkdir -p /var/log/telegrafpy /var/lib/telegrafpy/data \
    && chown -R telegrafpy:telegrafpy /app /var/log/telegrafpy /var/lib/telegrafpy \
    && chmod +x main_v2.py

# Set environment variables
ENV PATH="/home/telegrafpy/.local/bin:$PATH"
ENV PYTHONPATH="/app:$PYTHONPATH"
ENV TELEGRAFPY_CONFIG="/app/config/telegrafpy.toml"
ENV TELEGRAFPY_LOG_LEVEL="INFO"
ENV TELEGRAFPY_LOG_FILE="/var/log/telegrafpy/telegrafpy.log"

# Switch to non-root user
USER telegrafpy

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import requests; requests.get('http://localhost:8086/health', timeout=5)" || exit 1

# Expose default ports
EXPOSE 8086 9090

# Use dumb-init for proper signal handling
ENTRYPOINT ["dumb-init", "--"]

# Default command (can be overridden)
CMD ["python", "main_v2.py", "--config", "/app/config/telegrafpy.toml"]