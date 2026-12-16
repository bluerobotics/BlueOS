# This file is used to define general configurations for the app

from typedefs import AddressMode, InterfaceAddress, NetworkInterface, Route

SERVICE_NAME = "cable-guy"

# The default profile is saved under this name, whichever port ends up carrying it
DEFAULT_ETHERNET = "eth0"

# If no valid configuration is found, this will be used as the default
DEFAULT_NETWORK_INTERFACES = [
    NetworkInterface(
        name=DEFAULT_ETHERNET,
        addresses=[
            InterfaceAddress(ip="192.168.2.2", mode=AddressMode.BackupServer),
            InterfaceAddress(ip="0.0.0.0", mode=AddressMode.Client),
        ],
        routes=[
            Route(
                destination="224.0.0.0/4",
                gateway=None,
                priority=None,
                managed=True,
            )
        ],
    ),
    NetworkInterface(name="usb0", addresses=[InterfaceAddress(ip="192.168.3.1", mode=AddressMode.Server)], routes=[]),
]
