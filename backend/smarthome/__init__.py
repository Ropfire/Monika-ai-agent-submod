"""Home Assistant integration, access control, proactive event routing & capability gateway."""
from backend.smarthome.acl import HAAccessPolicy, PermissionGate
from backend.smarthome.client import HomeAssistantService, create_smarthome_service
from backend.smarthome.delivery import (
    AsyncOutbox,
    CapabilityGateway,
    ProactiveDeliveryManager,
    simplify_for_spoken_delivery,
)
from backend.smarthome.events import HAEventRouter
from backend.smarthome.routes import smarthome_router

__all__ = [
    "AsyncOutbox",
    "CapabilityGateway",
    "HAAccessPolicy",
    "HAEventRouter",
    "HomeAssistantService",
    "PermissionGate",
    "ProactiveDeliveryManager",
    "create_smarthome_service",
    "simplify_for_spoken_delivery",
    "smarthome_router",
]
