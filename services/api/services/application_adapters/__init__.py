from services.api.services.application_adapters.base import (
    BaseApplicationAdapter,
    detect_safety_obstacle,
    extract_destination_domain,
)
from services.api.services.application_adapters.demo_adapter import DemoApplicationAdapter
from services.api.services.application_adapters.handoff_adapter import ExternalHandoffAdapter
from services.api.services.application_adapters.registry import (
    ApplicationAdapterRegistry,
    default_application_adapter_registry,
)

__all__ = [
    "BaseApplicationAdapter",
    "DemoApplicationAdapter",
    "ExternalHandoffAdapter",
    "ApplicationAdapterRegistry",
    "default_application_adapter_registry",
    "detect_safety_obstacle",
    "extract_destination_domain",
]
