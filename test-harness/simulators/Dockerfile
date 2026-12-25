# Lightweight image for the data/protocol simulators.
FROM python:3.11-slim

WORKDIR /sim
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY mqtt_publisher.py http_metrics_server.py ./

# Default command is overridden per-service in the compose files.
CMD ["python", "mqtt_publisher.py"]
