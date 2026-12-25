# plugins/inputs/snmp_input.py
try:
    from pysnmp.hlapi.v3arch.asyncio import (
        SnmpEngine, CommunityData, UdpTransportTarget, ContextData,
        ObjectType, ObjectIdentity, get_cmd
    )
    from pysnmp.proto.rfc1905 import EndOfMibView, NoSuchInstance, NoSuchObject
    SNMP_AVAILABLE = True
except ImportError:
    SNMP_AVAILABLE = False

import logging
from typing import Optional, List
from base import Metric, InputPlugin

class SNMPInputPlugin(InputPlugin):
    def __init__(self, host: str, community: str, oids: list, port: int = 161,
                 timeout: int = 10, retries: int = 3,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        if not SNMP_AVAILABLE:
            raise ImportError("pysnmp library not available. Install with: pip install 'pysnmp>=7.1'")

        self.host = host
        self.community = community
        self.oids = oids
        self.port = port
        self.timeout = timeout
        self.retries = retries
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

    async def gather(self) -> List[Metric]:
        """Read all OIDs with one SNMP v2c GET"""
        engine = SnmpEngine()
        try:
            target = await UdpTransportTarget.create(
                (self.host, self.port), timeout=self.timeout, retries=self.retries)
            error, status, index, var_binds = await get_cmd(
                engine, CommunityData(self.community), target, ContextData(),
                *(ObjectType(ObjectIdentity(oid)) for oid in self.oids))
        except Exception as e:
            logging.error(f"SNMP request to {self.host}:{self.port} failed: {e}")
            return []
        finally:
            engine.close_dispatcher()

        if error or status:
            where = f" at {self.oids[int(index) - 1]}" if status and index else ""
            logging.error(f"SNMP error from {self.host}:{self.port}: {error or status.prettyPrint()}{where}")
            return []

        metrics = []
        for name, value in var_binds:
            oid = str(name.get_oid()) if hasattr(name, "get_oid") else str(name)
            if isinstance(value, (NoSuchObject, NoSuchInstance, EndOfMibView)):
                logging.warning(f"SNMP: {self.host} has no value for {oid}")
                continue
            text = value.prettyPrint()
            try:
                fields = {"value": float(text) if "." in text else int(text), "value_str": text}
            except ValueError:
                fields = {"value": text}
            metrics.append(Metric(name="snmp", tags={"host": self.host, "oid": oid}, fields=fields))
        return metrics
