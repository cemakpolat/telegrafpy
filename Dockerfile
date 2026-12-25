# Multi-stage build for TelegrafPy
FROM python:3.11-slim AS builder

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

# Default configuration; mount your own over it
RUN cp config/docker.toml config/telegrafpy.toml

# Create necessary directories and set permissions
RUN mkdir -p /var/log/telegrafpy /var/lib/telegrafpy/data \
    && chown -R telegrafpy:telegrafpy /app /var/log/telegrafpy /var/lib/telegrafpy \
    && chmod +x agent.py

# Set environment variables
ENV PATH="/home/telegrafpy/.local/bin:$PATH"
ENV PYTHONPATH="/app:$PYTHONPATH"
ENV TELEGRAFPY_CONFIG="/app/config/telegrafpy.toml"
ENV TELEGRAFPY_LOG_LEVEL="INFO"
ENV TELEGRAFPY_LOG_FILE="/var/log/telegrafpy/telegrafpy.log"

# Switch to non-root user
USER telegrafpy

# Health check. Exit code 7 = connection refused: this configuration has no web API.
# Then a running container is healthy; it ends when the agent does.
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -fsS http://localhost:8080/health; c=$?; [ $c -eq 0 ] || [ $c -eq 7 ]

# Expose default ports
EXPOSE 8080 9090

# Use dumb-init for proper signal handling
ENTRYPOINT ["dumb-init", "--"]

# Default command (can be overridden)
CMD ["python", "agent.py", "--config", "/app/config/telegrafpy.toml"]