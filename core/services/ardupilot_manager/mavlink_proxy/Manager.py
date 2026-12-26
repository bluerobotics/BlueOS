import os
import pathlib
from typing import List, Optional, Set, Type

# Plugins
# pylint: disable=unused-import
import mavlink_proxy.MAVLinkRouter
import mavlink_proxy.MAVLinkServer
import mavlink_proxy.MAVP2P
import mavlink_proxy.MAVProxy
import psutil
from loguru import logger
from mavlink_proxy.AbstractRouter import AbstractRouter
from mavlink_proxy.Endpoint import Endpoint
from mavlink_proxy.exceptions import (
    EndpointAlreadyExists,
    EndpointCreationFail,
    EndpointDeleteFail,
    EndpointUpdateFail,
    NoMasterMavlinkEndpoint,
)
from typedefs import TLogMode


class Manager:
    def __init__(self, preferred_tool: Optional[str] = None) -> None:
        available_interfaces = Manager.available_interfaces()
        if not available_interfaces:
            raise RuntimeError(
                "No MAVLink routers found,"
                " make sure that at least one is installed."
                f" Supported: {Manager.possible_interfaces()}"
            )

        if preferred_tool:
            self.tool = AbstractRouter.get_interface(preferred_tool)()
        else:
            self.tool = available_interfaces[0]()
        self.should_be_running = False
        self._last_valid_endpoints: Set[Endpoint] = set()

    @staticmethod
    def possible_interfaces() -> List[str]:
        return AbstractRouter.possible_interfaces()

    @staticmethod
    def available_interfaces() -> List[Type[AbstractRouter]]:
        return AbstractRouter.available_interfaces()

    def use(self, interface: AbstractRouter) -> None:
        self.tool = interface

    def add_endpoint(self, endpoint: Endpoint) -> None:
        self.tool.add_endpoint(endpoint)

    def remove_endpoint(self, endpoint: Endpoint) -> None:
        self.tool.remove_endpoint(endpoint)

    def add_endpoints(self, new_endpoints: Set[Endpoint]) -> None:
        for endpoint in new_endpoints:
            try:
                self.add_endpoint(endpoint)
            except Exception as error:
                self._reset_endpoints()
                raise EndpointCreationFail(
                    f"Failed adding endpoint '{endpoint.name}'. Endpoints reset to previous state."
                ) from error

    def remove_endpoints(self, endpoints_to_remove: Set[Endpoint]) -> None:
        protected_endpoints = {
            endpoint for endpoint in endpoints_to_remove if endpoint.protected and endpoint.is_supported()
        }
        if protected_endpoints:
            raise ValueError(f"Endpoints {[e.name for e in protected_endpoints]} are protected. Aborting operation.")

        for endpoint in endpoints_to_remove:
            try:
                self.remove_endpoint(endpoint)
            except Exception as error:
                self._reset_endpoints()
                raise EndpointDeleteFail(
                    f"Failed removing endpoint '{endpoint.name}'. Endpoints reset to previous state."
                ) from error

    def update_endpoints(self, endpoints_to_update: Set[Endpoint]) -> None:
        old_endpoints = self.endpoints()

        protected_endpoints = set(filter(lambda endpoint: endpoint.protected, endpoints_to_update))
        if protected_endpoints:
            raise ValueError(f"Endpoints {[e.name for e in protected_endpoints]} are protected. Aborting operation.")

        for updated_endpoint in endpoints_to_update:
            old_endpoint = next((e for e in old_endpoints if e.name == updated_endpoint.name), None)
            try:
                if not old_endpoint:
                    raise ValueError(f"Endpoint '{updated_endpoint.name}' does not exist.")
                self.remove_endpoint(old_endpoint)
                self.add_endpoint(updated_endpoint)
            except Exception as error:
                self._reset_endpoints()
                raise EndpointUpdateFail(
                    f"Failed updating endpoint '{updated_endpoint.name}'. Endpoints reset to previous state."
                ) from error

    def endpoints(self) -> Set[Endpoint]:
        return self.tool.endpoints()

    def clear_endpoints(self) -> None:
        """Remove all output endpoints."""
        self.tool.clear_endpoints()

    def _reset_endpoints(self) -> None:
        self.clear_endpoints()
        self.add_endpoints(self._last_valid_endpoints)

    @property
    def master_endpoint(self) -> Optional[Endpoint]:
        return self.tool.master_endpoint

    @master_endpoint.setter
    def master_endpoint(self, master_endpoint: Endpoint) -> None:
        self.tool.master_endpoint = master_endpoint

    async def start(self, master_endpoint: Endpoint) -> None:
        # If the tool is already running, don't start it again to avoid port conflicts
        if self.should_be_running and await self.is_running():
            return

        if not self.tool:
            logger.info("No tool selected. Falling back to the first one found")
            self.tool = self.available_interfaces()[0]()
        self.should_be_running = True
        await self.tool.start(master_endpoint)
        self._last_valid_endpoints = self.endpoints()

    async def set_preferred_router(self, router_name: str, default_endpoints: Optional[List[Endpoint]] = None) -> None:
        if default_endpoints is None:
            default_endpoints = []

        try:
            endpoints = self.endpoints()
            master_endpoint = self.master_endpoint
            logdir = self.tool.logdir()
            tlog_mode = self.tool.tlog_mode()
            await self.stop()
            self.tool = AbstractRouter.get_interface(router_name)()
            self.tool.set_logdir(logdir)
            self.tool.set_tlog_mode(tlog_mode)
            for endpoint in endpoints | set(default_endpoints):
                try:
                    self.tool.add_endpoint(endpoint)
                except EndpointAlreadyExists:
                    pass
                except Exception as error:
                    logger.warning(str(error))
            if master_endpoint:
                await self.start(master_endpoint)
        except Exception as error:
            logger.error(f"Failed to set preferred router to {router_name}. {error}")

    @staticmethod
    def kill_leftover_routers() -> None:
        """Kill routers that no manager owns, for example the ones a killed manager left running."""
        # shortcut: matches the process name only, so a mavproxy.py leftover (a python process) is not found
        names = {interface.binary_name() for interface in AbstractRouter.__subclasses__()}
        # A killed orphan stays a zombie when PID 1 does not reap it. Its name is still the router name
        # Skip routers in other PID namespaces, for example extensions, visible when core runs with --pid=host
        own_namespace = os.readlink("/proc/self/ns/pid")

        def is_leftover(process: psutil.Process) -> bool:
            try:
                return (
                    process.info["name"] in names
                    and process.info["status"] != psutil.STATUS_ZOMBIE
                    and os.readlink(f"/proc/{process.pid}/ns/pid") == own_namespace
                )
            except OSError:
                return False

        leftovers = list(filter(is_leftover, psutil.process_iter(["name", "status"])))
        for process in leftovers:
            logger.warning(f"Killing leftover router process {process.info['name']} (pid {process.pid})")
            try:
                process.kill()
            except psutil.NoSuchProcess:
                pass

    async def stop(self) -> None:
        self.should_be_running = False
        await self.tool.exit()

    async def restart(self, master_endpoint: Optional[Endpoint] = None) -> None:
        if master_endpoint:
            self.tool.master_endpoint = master_endpoint
        await self.tool.restart()
        self._last_valid_endpoints = self.endpoints()
        self.should_be_running = True

    def command_line(self) -> str:
        if self.master_endpoint is None:
            raise NoMasterMavlinkEndpoint("Mavlink master endpoint was not set. Cannot build command line.")
        return self.tool.assemble_command(self.master_endpoint)

    async def is_running(self) -> bool:
        return await self.tool.is_running()

    def router_name(self) -> str:
        return self.tool.name()

    def set_logdir(self, log_dir: pathlib.Path) -> None:
        self.tool.set_logdir(log_dir)

    def set_tlog_mode(self, mode: TLogMode) -> None:
        self.tool.set_tlog_mode(mode)

    def supports_tlog(self) -> bool:
        return self.tool.supports_tlog()
