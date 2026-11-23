import abc
import asyncio
from argparse import ArgumentParser, Namespace
from typing import List, Optional

import radio
from commonwealth.settings.manager import PydanticManager
from exceptions import CountryLinkError
from loguru import logger
from settings import CountrySettingsV1, SettingsV1
from typedefs import (
    RfkillStatus,
    SavedWifiNetwork,
    ScannedWifiNetwork,
    WifiCredentials,
    WifiStatus,
)
from wifi_handlers.wpa_supplicant.wpa_supplicant import WPASupplicant

# The firmware of the radio can refuse a channel that the regulatory database allows. The link then stops 1.2 to 5.3 s
# after the country is set, and the wifi state reports it up to 3.5 s later (measured on a Pi 5 with brcmfmac)
LINK_CHECK_S = 12


_country_lock = asyncio.Lock()


class AbstractWifiManager:
    wpa = WPASupplicant()

    def __init__(self) -> None:
        self._settings_manager: PydanticManager[SettingsV1] = PydanticManager("wifi-manager", SettingsV1)
        self._settings_manager.load()
        self._country_manager: PydanticManager[CountrySettingsV1] = PydanticManager(
            "wifi-manager-country", CountrySettingsV1
        )

    @abc.abstractmethod
    async def can_work(self) -> bool:
        """Check if the given wifi manager has the necessary tools/interfaces to work"""
        return True

    @abc.abstractmethod
    async def get_wifi_available(self) -> List[ScannedWifiNetwork]:
        """Get a dict from the wifi signals available"""
        raise NotImplementedError

    @abc.abstractmethod
    async def get_saved_wifi_network(self) -> List[SavedWifiNetwork]:
        """Get a list of saved wifi networks"""
        raise NotImplementedError

    @abc.abstractmethod
    async def get_current_network(self) -> Optional[SavedWifiNetwork]:
        """Get current network, if connected."""
        raise NotImplementedError

    @abc.abstractmethod
    async def hotspot_is_running(self) -> bool:
        """Check if the hotspot is running."""
        raise NotImplementedError

    @abc.abstractmethod
    async def supports_hotspot(self) -> bool:
        """Check if the wifi manager supports hotspot."""
        raise NotImplementedError

    @abc.abstractmethod
    async def set_hotspot_credentials(self, _credentials: WifiCredentials) -> None:
        """Set the hotspot credentials."""
        raise NotImplementedError

    @abc.abstractmethod
    async def try_connect_to_network(self, credentials: WifiCredentials, hidden: bool = False) -> None:
        """Try to connect to a network"""
        raise NotImplementedError

    @abc.abstractmethod
    async def status(self) -> WifiStatus:
        """Check wpa_supplicant status"""
        raise NotImplementedError

    async def disconnect(self) -> None:
        """Reconfigure wpa_supplicant
        This will force the reevaluation of the conf file
        """

    @abc.abstractmethod
    async def remove_network(self, ssid: str) -> None:
        """Remove a network from the wpa_supplicant conf file"""
        raise NotImplementedError

    @abc.abstractmethod
    def hotspot_credentials(self) -> WifiCredentials:
        """Get the hotspot credentials."""
        raise NotImplementedError

    @abc.abstractmethod
    async def enable_hotspot(self, _save_settings: bool = True) -> bool:
        """Enable the hotspot."""
        raise NotImplementedError

    @abc.abstractmethod
    async def disable_hotspot(self, _save_settings: bool = True) -> None:
        """Disable the hotspot."""
        raise NotImplementedError

    @abc.abstractmethod
    def enable_smart_hotspot(self) -> None:
        """Enables the hotspot if there's no internet connection."""
        raise NotImplementedError

    @abc.abstractmethod
    def disable_smart_hotspot(self) -> None:
        """Disable the smart hotspot."""
        raise NotImplementedError

    @abc.abstractmethod
    def is_smart_hotspot_enabled(self) -> bool:
        return self._settings_manager.settings.smart_hotspot_enabled is True

    async def set_country(self, code: str, check_link: bool = True, unblock: bool = True) -> None:
        # A failure restores the previous country, which overlapping requests would mix up
        async with _country_lock:
            previous_saved = self._country_manager.settings.code
            previous = await radio.current_country() or previous_saved
            link_was_up = check_link and await self._link_up()
            await self._apply_country(code, unblock)
            if not link_was_up:
                return
            for _ in range(LINK_CHECK_S):
                await asyncio.sleep(1)
                if not await self._link_up():
                    break
            else:
                return
            try:
                if previous is not None:
                    await self._apply_country(previous)
            except Exception as error:
                logger.exception(f"Could not restore the country {previous}.")
                raise CountryLinkError(
                    f"The wifi link dropped with the country {code}, and restoring {previous} failed, "
                    f"so the device may still use {code}."
                ) from error
            finally:
                # The kernel country is not always the saved one, for example before the saved one is applied at start
                self._country_manager.settings.code = previous_saved
                try:
                    self._country_manager.save()
                except Exception:
                    # Or this error would replace the CountryLinkError, and the client would get a 500
                    logger.exception("Could not save the previous country.")
            if previous is None:
                raise CountryLinkError(
                    f"The wifi link dropped with the country {code}. The previous country is unknown."
                )
            raise CountryLinkError(
                f"The wifi link dropped with the country {code}, so {previous} was restored. "
                "The link can need some seconds to come back."
            )

    async def _link_up(self) -> bool:
        try:
            return (await self.status()).wpa_state == "COMPLETED"
        except Exception:
            return False

    async def _apply_country(self, code: str, unblock: bool = True) -> None:
        # Choosing a country implies the user wants the radio on, as raspi-config does
        if unblock:
            await self.rfkill_unblock()
        await radio.set_country(code)
        previous_country = self._country_manager.settings.code
        if previous_country == code:
            return
        self._country_manager.settings.code = code
        try:
            self._country_manager.save()
        except Exception:
            # Or a later unrelated save would persist a country the request failed to apply
            self._country_manager.settings.code = previous_country
            raise

    async def apply_saved_country(self) -> None:
        # Never forcing a default: the country can already have been set by the user outside of BlueOS
        saved_country = self._country_manager.settings.code
        # Skipping when it is already active also avoids rewriting wpa_supplicant.conf on every boot
        if saved_country is not None and await radio.current_country() != saved_country:
            # No link check: the start of the service must not wait for it, and the user already got it accepted
            await self.set_country(saved_country, check_link=False, unblock=False)

    async def unblock_while_country_is_unset(self) -> None:
        # Raspberry Pi OS blocks the radio until a country is set, so a block with a country set is the user's
        if self._country_manager.settings.code is None and await radio.current_country() == radio.WORLD_CODE:
            await self.rfkill_unblock()

    async def rfkill_status(self) -> RfkillStatus:
        return await radio.rfkill_status()

    async def rfkill_unblock(self) -> None:
        await radio.rfkill_unblock()

    @abc.abstractmethod
    async def start(self) -> None:
        """Start the wifi manager"""
        raise NotImplementedError

    def configure(self, _parser: Namespace) -> None:
        """Configure the wifi manager"""

    def add_arguments(self, _parser: ArgumentParser) -> None:
        """Add arguments to the parser"""
