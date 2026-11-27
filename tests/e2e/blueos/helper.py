from typing import Literal, TypedDict

from blueos.http import request


# Mirrors core/services/helper/main.py
class Website(TypedDict):
    hostname: str
    path: str
    port: int


class WebsiteStatus(TypedDict):
    site: Website
    online: bool
    error: str | None
    error_kind: Literal["dns", "timeout"] | None


class ServiceMetadata(TypedDict):
    name: str
    description: str
    icon: str
    company: str
    version: str
    webpage: str
    api: str
    route: str | None
    new_page: bool | None
    extra_query: str | None
    avoid_iframes: bool | None
    sanitized_name: str | None
    works_in_relative_paths: bool | None
    extras: dict[str, str] | None


class ServiceInfo(TypedDict):
    valid: bool
    title: str
    documentation_url: str
    versions: list[str]
    port: int
    path: str | None
    metadata: ServiceMetadata | None


class Helper:
    def __init__(self, base_url: str) -> None:
        self.url = f"{base_url}/helper/v1.0"

    def internet_access(self) -> dict[str, WebsiteStatus]:
        """The sites BlueOS checks, with whether each one is online"""
        result: dict[str, WebsiteStatus] = request("GET", f"{self.url}/check_internet_access")
        return result

    def web_services(self) -> list[ServiceInfo]:
        result: list[ServiceInfo] = request("GET", f"{self.url}/web_services")
        return result
