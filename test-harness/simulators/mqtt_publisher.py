#!/usr/bin/env python3
"""
MQTT data simulator — publishes realistic IoT sensor telemetry to an MQTT broker
so TelegrafPy's `mqtt` input plugin can consume it.

Each message is a JSON object (becomes a Metric's fields). The simulator models a
fleet of devices, each emitting temperature / humidity / pressure / battery, with
gentle random walk plus optional fault injection so you can watch the pipeline (and
the agentic layer) react.

Configuration via environment variables:
  MQTT_BROKER        broker host                       (default: mosquitto)
  MQTT_PORT          broker port                       (default: 1883)
  MQTT_TOPIC_BASE    topic prefix; device id appended  (default: sensors/telemetry)
  MQTT_DEVICES       number of simulated devices       (default: 5)
  PUBLISH_INTERVAL   seconds between publish rounds     (default: 2.0)
  ANOMALY_AFTER      seconds before fault injection; 0 disables (default: 60)
  ANOMALY_KIND       spike | dropout | drift           (default: spike)
  QOS                MQTT QoS level                     (default: 0)

Topic layout: <MQTT_TOPIC_BASE>/<device_id>   e.g. sensors/telemetry/device-03
Subscribe in TelegrafPy with: topic = "sensors/telemetry/#"
"""

import json
import os
import random
import signal
import sys
import time

import paho.mqtt.client as mqtt

BROKER = os.environ.get("MQTT_BROKER", "mosquitto")
PORT = int(os.environ.get("MQTT_PORT", "1883"))
TOPIC_BASE = os.environ.get("MQTT_TOPIC_BASE", "sensors/telemetry")
N_DEVICES = int(os.environ.get("MQTT_DEVICES", "5"))
INTERVAL = float(os.environ.get("PUBLISH_INTERVAL", "2.0"))
ANOMALY_AFTER = float(os.environ.get("ANOMALY_AFTER", "60"))
ANOMALY_KIND = os.environ.get("ANOMALY_KIND", "spike").lower()
QOS = int(os.environ.get("QOS", "0"))

_running = True


def _stop(*_):
    global _running
    _running = False


signal.signal(signal.SIGTERM, _stop)
signal.signal(signal.SIGINT, _stop)


class Device:
    """A single simulated sensor with a slow random walk around a baseline."""

    def __init__(self, device_id: str):
        self.id = device_id
        self.temperature = random.uniform(18.0, 24.0)
        self.humidity = random.uniform(40.0, 60.0)
        self.pressure = random.uniform(1005.0, 1020.0)
        self.battery = random.uniform(80.0, 100.0)

    def step(self) -> None:
        self.temperature += random.uniform(-0.3, 0.3)
        self.humidity = max(0.0, min(100.0, self.humidity + random.uniform(-0.8, 0.8)))
        self.pressure += random.uniform(-0.4, 0.4)
        self.battery = max(0.0, self.battery - random.uniform(0.0, 0.05))

    def reading(self, fault: str = "") -> dict:
        temp = self.temperature
        hum = self.humidity
        if fault == "spike":
            temp += random.uniform(30.0, 50.0)          # sudden overheating
        elif fault == "drift":
            temp += 15.0                                # sustained drift above normal
        elif fault == "dropout":
            return {"device_id": self.id, "status": "offline"}  # missing sensor fields

        return {
            "device_id": self.id,
            "temperature": round(temp, 2),
            "humidity": round(hum, 2),
            "pressure": round(self.pressure, 2),
            "battery": round(self.battery, 2),
            "status": "ok",
        }


def main() -> int:
    client = mqtt.Client(client_id="telegrafpy-sim-publisher")

    # Retry connect until the broker is up (compose ordering is best-effort).
    for attempt in range(30):
        if not _running:
            return 0
        try:
            client.connect(BROKER, PORT, keepalive=30)
            break
        except Exception as e:
            print(f"[sim] broker {BROKER}:{PORT} not ready ({e}); retry {attempt + 1}/30", flush=True)
            time.sleep(2)
    else:
        print("[sim] could not reach broker; giving up", flush=True)
        return 1

    client.loop_start()
    devices = [Device(f"device-{i:02d}") for i in range(1, N_DEVICES + 1)]
    print(f"[sim] publishing {N_DEVICES} devices to {TOPIC_BASE}/<id> every {INTERVAL}s "
          f"(anomaly '{ANOMALY_KIND}' after {ANOMALY_AFTER}s)", flush=True)

    start = time.time()
    anomaly_active = False
    rounds = 0
    while _running:
        elapsed = time.time() - start
        if ANOMALY_AFTER and not anomaly_active and elapsed >= ANOMALY_AFTER:
            anomaly_active = True
            print(f"[sim] >>> injecting anomaly '{ANOMALY_KIND}' on device-01", flush=True)

        for idx, dev in enumerate(devices):
            dev.step()
            # Only the first device faults, so you can compare healthy vs faulty.
            fault = ANOMALY_KIND if (anomaly_active and idx == 0) else ""
            payload = dev.reading(fault)
            topic = f"{TOPIC_BASE}/{dev.id}"
            client.publish(topic, json.dumps(payload), qos=QOS)

        rounds += 1
        if rounds % 10 == 0:
            print(f"[sim] published {rounds} rounds ({rounds * N_DEVICES} msgs)", flush=True)
        time.sleep(INTERVAL)

    client.loop_stop()
    client.disconnect()
    print("[sim] stopped", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
