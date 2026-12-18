from typing import Annotated, Any, Dict, List, Optional, Set

from commonwealth.settings.settings import PydanticSettings
from pydantic import BaseModel, Field, StringConstraints, model_validator


class Ping1dSettingsSpecV1(BaseModel):
    port: str
    mavlink_enabled: bool

    def __str__(self) -> str:
        return f"{self.port} - {self.mavlink_enabled}"

    @staticmethod
    def new(port: str, enabled: bool) -> "Ping1dSettingsSpecV1":
        return Ping1dSettingsSpecV1(port=port, mavlink_enabled=enabled)


class SettingsV1(PydanticSettings):
    ping1d_specs: List[Ping1dSettingsSpecV1] = Field(default_factory=list)
    ignored_ports: Set[str] = Field(default_factory=set)
    # no settings for ping360 as of V1

    def migrate(self, data: Dict[str, Any]) -> None:
        if data["VERSION"] == SettingsV1.STATIC_VERSION:
            return

        if data["VERSION"] < SettingsV1.STATIC_VERSION:
            super().migrate(data)

        data["VERSION"] = SettingsV1.STATIC_VERSION


class IgnoredPortOwnersV1(PydanticSettings):
    # In a file apart from SettingsV1: an older ping service does not load a file with a field that it does not know
    owners: Dict[str, str] = Field(default_factory=dict)

    def migrate(self, data: Dict[str, Any]) -> None:
        if data["VERSION"] == IgnoredPortOwnersV1.STATIC_VERSION:
            return

        if data["VERSION"] < IgnoredPortOwnersV1.STATIC_VERSION:
            super().migrate(data)

        data["VERSION"] = IgnoredPortOwnersV1.STATIC_VERSION


class IgnoredPort(BaseModel):
    path: str
    # Same constraint as the MAVLink endpoints owner. None means that the user added the port.
    owner: Optional[Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=50)]] = None

    @model_validator(mode="before")
    @classmethod
    def from_plain_path(cls, value: Any) -> Any:
        # A client can send a plain list of paths, as before the ports had an owner
        return {"path": value} if isinstance(value, str) else value


def with_saved_owners(
    ports: List[IgnoredPort], saved_owners: Dict[str, str], saved_ports: Set[str]
) -> Dict[str, Optional[str]]:
    """Path to owner. A port that comes without an owner, like in a plain list of paths, keeps its saved owner.
    An owner of a path that is not in saved_ports is stale, as an older version could have removed the port."""
    return {
        port.path: port.owner or (saved_owners.get(port.path) if port.path in saved_ports else None) for port in ports
    }
