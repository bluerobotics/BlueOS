{ pkgs, ... }:
{
  # Ethernet cable between BlueOS' eth0 and the router's switch port, router-vehicle.
  # netdevsim creates simulated physical interfaces, and wires two of them together like a cable
  boot.kernelModules = [ "netdevsim" ];

  # Names the interfaces
  services.udev.extraRules = ''
    SUBSYSTEM=="net", ACTION=="add", KERNELS=="netdevsim1", NAME="eth0"
    SUBSYSTEM=="net", ACTION=="add", KERNELS=="netdevsim2", NAME="router-vehicle"
  '';

  # The router container takes it when it starts
  networking.networkmanager.unmanaged = [ "interface-name:router-vehicle" ];

  systemd.services.vehicle-cable = {
    requiredBy = [ "container@router.service" ];
    before = [ "container@router.service" ];
    # Restarting the router container must not create the cable again
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    script = ''
      # Two simulated network cards, with one interface each
      echo "1 1" > /sys/bus/netdevsim/new_device
      echo "2 1" > /sys/bus/netdevsim/new_device
      udevadm wait --timeout 30 /sys/class/net/eth0 /sys/class/net/router-vehicle

      # netdevsim turns multicast off, and mDNS needs it
      ${pkgs.iproute2}/bin/ip link set eth0 multicast on
      ${pkgs.iproute2}/bin/ip link set router-vehicle multicast on

      # Plugs the cable between them, each end given by its netns
      exec 3</proc/self/ns/net
      echo "3:$(cat /sys/class/net/eth0/ifindex) 3:$(cat /sys/class/net/router-vehicle/ifindex)" \
        > /sys/bus/netdevsim/link_device
    '';
  };
}
