#!/usr/bin/env python3
"""
Device Simulators for Testing TelegrafPy Communication
Simulates various IoT devices and protocols for comprehensive testing
"""

import asyncio
import json
import time
import random
import logging
import socket
import threading
from datetime import datetime
import paho.mqtt.client as mqtt

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


class MQTTDeviceSimulator:
    """Simulates IoT devices publishing data via MQTT"""

    def __init__(self, broker: str, port: int, device_count: int = 5):
        self.broker = broker
        self.port = port
        self.device_count = device_count
        self.devices = []
        self.running = False

    def create_device(self, device_id: str, device_type: str):
        """Create a simulated device"""
        client = mqtt.Client(client_id=f"{device_type}_{device_id}")

        def on_connect(client, userdata, flags, rc):
            if rc == 0:
                logger.info(f"Device {device_id} connected to MQTT broker")
            else:
                logger.error(f"Device {device_id} failed to connect: {rc}")

        client.on_connect = on_connect

        try:
            client.connect(self.broker, self.port, 60)
            client.loop_start()
            return client
        except Exception as e:
            logger.error(f"Failed to create device {device_id}: {e}")
            return None

    def generate_sensor_data(self, device_id: str, device_type: str):
        """Generate realistic sensor data based on device type"""
        base_data = {
            "device_id": device_id,
            "device_type": device_type,
            "timestamp": int(time.time()),
            "location": f"building_{random.randint(1, 3)}_floor_{random.randint(1, 5)}"
        }

        if device_type == "temperature":
            base_data.update({
                "temperature_celsius": round(random.uniform(18.0, 28.0), 2),
                "humidity_percent": round(random.uniform(30.0, 70.0), 2),
                "battery_level": random.randint(85, 100)
            })
        elif device_type == "motion":
            base_data.update({
                "motion_detected": random.choice([True, False]),
                "confidence": round(random.uniform(0.7, 1.0), 3),
                "battery_level": random.randint(70, 100)
            })
        elif device_type == "air_quality":
            base_data.update({
                "co2_ppm": random.randint(400, 1200),
                "pm25_ugm3": round(random.uniform(5.0, 50.0), 2),
                "voc_ppb": round(random.uniform(0.1, 2.0), 3),
                "battery_level": random.randint(60, 100)
            })

        return base_data

    async def run_device(self, device_id: str, device_type: str, interval: int = 10):
        """Run a single device simulation"""
        client = self.create_device(device_id, device_type)
        if not client:
            return

        topic = f"sensors/{device_type}/{device_id}/data"

        while self.running:
            try:
                data = self.generate_sensor_data(device_id, device_type)
                payload = json.dumps(data)

                result = client.publish(topic, payload, qos=1)
                if result.rc == mqtt.MQTT_ERR_SUCCESS:
                    logger.debug(f"Device {device_id} published data: {data}")
                else:
                    logger.warning(f"Device {device_id} failed to publish: {result.rc}")

                await asyncio.sleep(interval + random.uniform(-2, 2))  # Add jitter

            except Exception as e:
                logger.error(f"Error in device {device_id}: {e}")
                await asyncio.sleep(5)  # Wait before retrying

        client.loop_stop()
        client.disconnect()

    async def start_simulation(self, duration: int = 300):
        """Start the device simulation"""
        self.running = True
        logger.info(f"Starting MQTT device simulation with {self.device_count} devices")

        device_types = ["temperature", "motion", "air_quality"]
        tasks = []

        for i in range(self.device_count):
            device_type = device_types[i % len(device_types)]
            device_id = f"dev_{i:03d}"
            interval = random.randint(8, 15)  # Random interval between 8-15 seconds

            task = asyncio.create_task(self.run_device(device_id, device_type, interval))
            tasks.append(task)

        # Run for specified duration
        await asyncio.sleep(duration)
        self.running = False

        # Wait for all tasks to complete
        await asyncio.gather(*tasks, return_exceptions=True)
        logger.info("MQTT device simulation completed")


class HTTPAPISimulator:
    """Simulates HTTP API endpoints with sensor data"""

    def __init__(self, host: str = "localhost", port: int = 8080):
        self.host = host
        self.port = port
        self.server = None

    def generate_api_response(self):
        """Generate API response with multiple sensor readings"""
        return {
            "timestamp": datetime.now().isoformat(),
            "building_id": "main_campus",
            "sensors": [
                {
                    "id": f"sensor_{i}",
                    "type": random.choice(["temperature", "humidity", "pressure"]),
                    "value": round(random.uniform(10.0, 50.0), 2),
                    "unit": random.choice(["celsius", "percent", "hPa"]),
                    "status": random.choice(["online", "online", "online", "warning"])
                }
                for i in range(random.randint(3, 8))
            ],
            "system_health": {
                "cpu_usage": round(random.uniform(10.0, 80.0), 1),
                "memory_usage": round(random.uniform(20.0, 70.0), 1),
                "disk_usage": round(random.uniform(30.0, 90.0), 1)
            }
        }

    async def handle_request(self, reader, writer):
        """Handle HTTP requests"""
        try:
            # Read request
            request = await reader.read(1024)
            request_line = request.decode().split('\n')[0]

            # Generate response
            data = self.generate_api_response()
            response_body = json.dumps(data, indent=2)

            # Send HTTP response
            response = (
                "HTTP/1.1 200 OK\r\n"
                "Content-Type: application/json\r\n"
                "Access-Control-Allow-Origin: *\r\n"
                f"Content-Length: {len(response_body)}\r\n"
                "\r\n"
                f"{response_body}"
            )

            writer.write(response.encode())
            await writer.drain()
            writer.close()

            logger.debug(f"Served API request: {request_line.strip()}")

        except Exception as e:
            logger.error(f"Error handling HTTP request: {e}")

    async def start_server(self):
        """Start the HTTP API server"""
        self.server = await asyncio.start_server(
            self.handle_request, self.host, self.port
        )

        logger.info(f"HTTP API simulator started on http://{self.host}:{self.port}")

        async with self.server:
            await self.server.serve_forever()


class SyslogSimulator:
    """Simulates syslog messages from various systems"""

    def __init__(self, target_host: str = "localhost", target_port: int = 514):
        self.target_host = target_host
        self.target_port = target_port
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def generate_syslog_message(self):
        """Generate RFC3164 syslog messages"""
        facilities = {
            "kernel": 0, "user": 1, "mail": 2, "daemon": 3,
            "auth": 4, "syslog": 5, "lpr": 6, "news": 7
        }

        severities = {
            "emergency": 0, "alert": 1, "critical": 2, "error": 3,
            "warning": 4, "notice": 5, "info": 6, "debug": 7
        }

        facility = random.choice(list(facilities.values()))
        severity = random.choice(list(severities.values()))
        priority = facility * 8 + severity

        hostname = random.choice(["server01", "gateway02", "sensor03", "controller04"])
        process = random.choice(["systemd", "nginx", "telegraf", "sensor_daemon"])

        messages = [
            f"{process}: Service started successfully",
            f"{process}: Connection established to remote host",
            f"{process}: Data processing completed",
            f"{process}: Warning: High memory usage detected",
            f"{process}: Error: Failed to connect to database",
            f"{process}: Info: Configuration reloaded"
        ]

        message = random.choice(messages)
        timestamp = time.strftime("%b %d %H:%M:%S")

        syslog_msg = f"<{priority}>{timestamp} {hostname} {message}"
        return syslog_msg

    async def send_messages(self, count: int = 100, interval: float = 2.0):
        """Send syslog messages"""
        logger.info(f"Starting syslog simulation - sending {count} messages")

        for i in range(count):
            try:
                message = self.generate_syslog_message()
                self.sock.sendto(message.encode(), (self.target_host, self.target_port))
                logger.debug(f"Sent syslog message: {message}")

                await asyncio.sleep(interval + random.uniform(-0.5, 0.5))

            except Exception as e:
                logger.error(f"Error sending syslog message: {e}")

        logger.info("Syslog simulation completed")


class CoAPSimulator:
    """Simulates CoAP server with sensor endpoints"""

    def __init__(self, host: str = "localhost", port: int = 5683):
        self.host = host
        self.port = port

    def generate_coap_response(self):
        """Generate CoAP response payload"""
        return {
            "timestamp": int(time.time()),
            "node_id": f"coap_node_{random.randint(1, 10)}",
            "sensors": {
                "temperature": round(random.uniform(15.0, 35.0), 2),
                "pressure": round(random.uniform(980.0, 1050.0), 2),
                "light_level": random.randint(0, 1023)
            },
            "battery": {
                "voltage": round(random.uniform(3.0, 4.2), 2),
                "percentage": random.randint(20, 100)
            }
        }

    async def start_server(self):
        """Start CoAP server (simplified simulation)"""
        # This is a simplified CoAP simulation
        # In practice, you'd use a library like aiocoap
        logger.info(f"CoAP simulator would start on coap://{self.host}:{self.port}")
        logger.info("Note: Full CoAP implementation requires aiocoap library")

        # Simulate server running
        while True:
            await asyncio.sleep(10)
            data = self.generate_coap_response()
            logger.debug(f"CoAP server data: {data}")


async def run_comprehensive_simulation():
    """Run all device simulators concurrently"""
    logger.info("Starting comprehensive device simulation")

    # Create simulators
    mqtt_sim = MQTTDeviceSimulator("broker.emqx.io", 1883, device_count=3)
    http_sim = HTTPAPISimulator("localhost", 8080)
    syslog_sim = SyslogSimulator("localhost", 514)

    # Run simulations concurrently
    tasks = [
        asyncio.create_task(mqtt_sim.start_simulation(duration=180)),
        asyncio.create_task(http_sim.start_server()),
        asyncio.create_task(syslog_sim.send_messages(count=50, interval=3.0))
    ]

    try:
        await asyncio.gather(*tasks, return_exceptions=True)
    except KeyboardInterrupt:
        logger.info("Simulation interrupted by user")
    except Exception as e:
        logger.error(f"Simulation error: {e}")

    logger.info("Device simulation completed")


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1:
        sim_type = sys.argv[1].lower()

        if sim_type == "mqtt":
            sim = MQTTDeviceSimulator("broker.emqx.io", 1883, 5)
            asyncio.run(sim.start_simulation(300))

        elif sim_type == "http":
            sim = HTTPAPISimulator("localhost", 8080)
            asyncio.run(sim.start_server())

        elif sim_type == "syslog":
            sim = SyslogSimulator("localhost", 514)
            asyncio.run(sim.send_messages(100, 2.0))

        elif sim_type == "all":
            asyncio.run(run_comprehensive_simulation())

        else:
            print("Usage: python simulate_devices.py [mqtt|http|syslog|all]")

    else:
        # Run MQTT simulation by default
        sim = MQTTDeviceSimulator("broker.emqx.io", 1883, 3)
        asyncio.run(sim.start_simulation(120))