from targets.target import Target


class Radios:
    """The radios of a netns that targets/sil/image/network moves there, a radio is in use while its link is up"""

    def __init__(self, target: Target, netns: str) -> None:
        self.target = target
        self.netns = netns

    def exec(self, command: str) -> str:
        return self.target.shell(f"sudo ip netns exec {self.netns} {command}")

    def take(self) -> str:
        for line in self.exec("ip -brief link show").splitlines():
            interface, *_, flags = line.split()
            if interface.startswith("wlan") and "UP" not in flags.strip("<>").split(","):
                self.exec(f"ip link set {interface} up")
                return interface
        raise RuntimeError(
            f"all radios in the {self.netns} netns are in use, add more in targets/sil/image/network/radios.nix"
        )

    def release(self, interface: str) -> None:
        self.exec(f"ip link set {interface} down")
