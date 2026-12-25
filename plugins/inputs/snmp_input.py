# plugins/inputs/snmp_input.py
try:
    from pysnmp.hlapi import (
        SnmpEngine, CommunityData, UdpTransportTarget, ContextData,
        ObjectType, ObjectIdentity, nextCmd, getCmd
    )
    from pysnmp.error import PySnmpError
    SNMP_AVAILABLE = True
except ImportError:
    SNMP_AVAILABLE = False
    PySnmpError = Exception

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
            raise ImportError("pysnmp library not available. Install with: pip install pysnmp")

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

    def gather(self) -> list[Metric]:
        metrics = []

        for oid in self.oids:
            try:
                # Create SNMP engine and transport target with proper error handling
                engine = SnmpEngine()
                community_data = CommunityData(self.community)
                transport_target = UdpTransportTarget(
                    (self.host, self.port),
                    timeout=self.timeout,
                    retries=self.retries
                )
                context_data = ContextData()
                object_type = ObjectType(ObjectIdentity(oid))

                # Perform SNMP GET operation
                error_indication, error_status, error_index, var_binds = next(
                    getCmd(engine, community_data, transport_target, context_data, object_type)
                )

                if error_indication:
                    logging.error(f"SNMP error indication for {oid}: {error_indication}")
                    continue

                if error_status:
                    logging.error(f"SNMP error status for {oid}: {error_status.prettyPrint()} at {error_index and var_binds[int(error_index) - 1][0] or '?'}")
                    continue

                # Process successful response
                for var_bind in var_binds:
                    oid_str = str(var_bind[0])
                    value = var_bind[1]

                    # Convert SNMP value to appropriate Python type
                    try:
                        if hasattr(value, 'prettyPrint'):
                            value_str = value.prettyPrint()
                        else:
                            value_str = str(value)

                        # Try to convert to numeric if possible
                        try:
                            if '.' in value_str:
                                numeric_value = float(value_str)
                            else:
                                numeric_value = int(value_str)
                            fields = {"value": numeric_value, "value_str": value_str}
                        except ValueError:
                            fields = {"value": value_str}

                        metric = Metric(
                            name="snmp",
                            tags={
                                "host": self.host,
                                "oid": oid_str,
                                "community": self.community
                            },
                            fields=fields
                        )
                        metrics.append(metric)

                    except Exception as e:
                        logging.error(f"Error processing SNMP value for {oid_str}: {e}")

            except PySnmpError as e:
                logging.error(f"PySnmp error for OID {oid}: {e}")
            except Exception as e:
                logging.error(f"Unexpected error querying SNMP OID {oid}: {e}")

        return metrics