# plugins/inputs/snmp_input.py
try:
    from pysnmp.hlapi.v3arch.asyncio import (
        SnmpEngine, CommunityData, UdpTransportTarget, ContextData,
        ObjectType, ObjectIdentity, UsmUserData, get_cmd
    )
    import pysnmp.hlapi.v3arch.asyncio as hlapi
    from pysnmp.proto.rfc1905 import EndOfMibView, NoSuchInstance, NoSuchObject
    SNMP_AVAILABLE = True
except ImportError:
    SNMP_AVAILABLE = False

import logging
from typing import Optional, List
from base import Metric, InputPlugin, ReadError

AUTH_PROTOCOLS = {"MD5": "usmHMACMD5AuthProtocol", "SHA": "usmHMACSHAAuthProtocol",
                  "SHA224": "usmHMAC128SHA224AuthProtocol", "SHA256": "usmHMAC192SHA256AuthProtocol",
                  "SHA384": "usmHMAC256SHA384AuthProtocol", "SHA512": "usmHMAC384SHA512AuthProtocol"}
PRIV_PROTOCOLS = {"DES": "usmDESPrivProtocol", "AES": "usmAesCfb128Protocol", "AES192": "usmAesCfb192Protocol",
                  "AES256": "usmAesCfb256Protocol"}


class SNMPInputPlugin(InputPlugin):
    def __init__(self, host: str, community: Optional[str] = None, oids: Optional[list] = None, port: int = 161,
                 timeout: int = 10, retries: int = 3,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 sec_name: Optional[str] = None,
                 auth_protocol: str = "SHA256", auth_password: Optional[str] = None,
                 priv_protocol: str = "AES", priv_password: Optional[str] = None,
                 context_name: str = ""):
        """community: for SNMP v2c, which is not encrypted.
        sec_name: the user, for SNMP v3. auth_password (at least 8 characters) proves who is asking,
        priv_password also encrypts."""
        if not SNMP_AVAILABLE:
            raise ImportError("pysnmp library not available. Install with: pip install 'pysnmp>=7.1'")

        if not oids:
            raise ValueError("snmp: oids is missing")
        if bool(community) == bool(sec_name):
            raise ValueError("snmp: give either community (v2c) or sec_name (v3)")
        if priv_password and not auth_password:
            raise ValueError("snmp: priv_password needs auth_password")
        if auth_protocol.upper() not in AUTH_PROTOCOLS or priv_protocol.upper() not in PRIV_PROTOCOLS:
            raise ValueError(f"snmp: auth_protocol is one of {', '.join(AUTH_PROTOCOLS)}, "
                             f"priv_protocol one of {', '.join(PRIV_PROTOCOLS)}")
        if sec_name:
            keys = {}
            if auth_password:
                keys.update(authKey=auth_password, authProtocol=getattr(hlapi, AUTH_PROTOCOLS[auth_protocol.upper()]))
            if priv_password:
                keys.update(privKey=priv_password, privProtocol=getattr(hlapi, PRIV_PROTOCOLS[priv_protocol.upper()]))
            self.login = UsmUserData(sec_name, **keys)
        else:
            self.login = CommunityData(community)
        self.context_name = context_name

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
        """Read all OIDs with one GET"""
        engine = SnmpEngine()
        try:
            target = await UdpTransportTarget.create(
                (self.host, self.port), timeout=self.timeout, retries=self.retries)
            error, status, index, var_binds = await get_cmd(
                engine, self.login, target, ContextData(contextName=self.context_name.encode()),
                *(ObjectType(ObjectIdentity(oid)) for oid in self.oids))
        except Exception as e:
            raise ReadError(f"SNMP request to {self.host}:{self.port} failed: {e}") from e
        finally:
            engine.close_dispatcher()

        if error or status:
            where = f" at {self.oids[int(index) - 1]}" if status and index else ""
            raise ReadError(f"SNMP error from {self.host}:{self.port}: {error or status.prettyPrint()}{where}")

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
