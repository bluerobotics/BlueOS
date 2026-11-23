from typing import Any, Dict, Optional

from commonwealth.settings.settings import PydanticSettings


class SettingsV1(PydanticSettings):
    hotspot_enabled: Optional[bool] = None
    hotspot_ssid: Optional[str] = None
    hotspot_password: Optional[str] = None
    smart_hotspot_enabled: Optional[bool] = None

    def migrate(self, data: Dict[str, Any]) -> None:
        if data["VERSION"] == SettingsV1.STATIC_VERSION:
            return

        if data["VERSION"] < SettingsV1.STATIC_VERSION:
            super().migrate(data)

        data["VERSION"] = SettingsV1.STATIC_VERSION


class CountrySettingsV1(PydanticSettings):
    # In a file apart from SettingsV1: an older wifi service does not load a file with a field that it does not know,
    # and then it resets the hotspot credentials
    code: Optional[str] = None

    def migrate(self, data: Dict[str, Any]) -> None:
        if data["VERSION"] == CountrySettingsV1.STATIC_VERSION:
            return

        if data["VERSION"] < CountrySettingsV1.STATIC_VERSION:
            super().migrate(data)

        data["VERSION"] = CountrySettingsV1.STATIC_VERSION
