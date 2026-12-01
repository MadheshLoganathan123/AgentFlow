from typing import Dict, List, Optional

from packages.contracts.application import AdapterDescriptor
from services.api.services.application_adapters.base import BaseApplicationAdapter
from services.api.services.application_adapters.demo_adapter import DemoApplicationAdapter
from services.api.services.application_adapters.handoff_adapter import ExternalHandoffAdapter


class ApplicationAdapterRegistry:
    """
    Central registry for Week 4 application submission & external-handoff adapters.
    Selects the safest direct adapter matching a destination URL and falls back
    deterministically to `ExternalHandoffAdapter` for unsupported portals.
    """

    def __init__(self) -> None:
        self._adapters: Dict[str, BaseApplicationAdapter] = {}
        self._fallback = ExternalHandoffAdapter()
        self._register_default_adapters()

    def _register_default_adapters(self) -> None:
        self.register(DemoApplicationAdapter())
        self.register(self._fallback)

    def register(self, adapter: BaseApplicationAdapter) -> None:
        self._adapters[adapter.adapter_name] = adapter

    def get(self, adapter_name: str) -> Optional[BaseApplicationAdapter]:
        return self._adapters.get(adapter_name)

    def select_adapter(
        self,
        destination_url: str,
        preferred_adapter: Optional[str] = None,
    ) -> BaseApplicationAdapter:
        """
        Select a direct assisted adapter if one explicitly supports the URL;
        otherwise fall back to `ExternalHandoffAdapter`.
        """
        if preferred_adapter and preferred_adapter in self._adapters:
            preferred = self._adapters[preferred_adapter]
            if preferred.supports_url(destination_url):
                return preferred

        for adapter in self._adapters.values():
            if adapter.adapter_name == self._fallback.adapter_name:
                continue
            if adapter.supports_url(destination_url):
                return adapter

        return self._fallback

    def list_adapters(self) -> List[BaseApplicationAdapter]:
        return list(self._adapters.values())

    def list_descriptors(self) -> List[AdapterDescriptor]:
        return [adapter.describe() for adapter in self._adapters.values()]


default_application_adapter_registry = ApplicationAdapterRegistry()
