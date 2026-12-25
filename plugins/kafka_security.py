"""Login and TLS settings shared by the Kafka input and output"""
from typing import Any, Dict, Optional
from plugins.tls import tls_context


def kafka_security(username: Optional[str] = None, password: Optional[str] = None, sasl_mechanism: str = "PLAIN",
                   **tls: Any) -> Dict[str, Any]:
    """These settings as arguments for KafkaConsumer() and KafkaProducer(); tls: see plugins/tls.py"""
    context = tls_context(**tls)
    options: Dict[str, Any] = {
        "security_protocol": ("SASL_" if username else "") + ("SSL" if context else "PLAINTEXT")}
    if context:
        options["ssl_context"] = context
    if username:
        options.update(sasl_mechanism=sasl_mechanism, sasl_plain_username=username, sasl_plain_password=password)
    return options
