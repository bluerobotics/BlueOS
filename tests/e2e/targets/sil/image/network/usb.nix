{ pkgs, ... }:
{
  # USB cable between BlueOS' usb0 and the client PC's client-usb, like ethernet.nix. It starts plugged, as the client
  # PC's NetworkManager brings client-usb up
  boot.kernelModules = [ "netdevsim" ];

  services.udev.extraRules = ''
    SUBSYSTEM=="net", ACTION=="add", KERNELS=="netdevsim3", NAME="usb0"
    SUBSYSTEM=="net", ACTION=="add", KERNELS=="netdevsim4", NAME="client-usb"
  '';

  # The client PC container takes it when it starts
  networking.networkmanager.unmanaged = [ "interface-name:client-usb" ];
  containers.client.interfaces = [ "client-usb" ];

  systemd.services.usb-cable = {
    requiredBy = [ "container@client.service" ];
    before = [ "container@client.service" ];
    # Both cables at once race for the kernel's eth* names
    after = [ "vehicle-cable.service" ];
    # Restarting the client PC container must not create the cable again
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    script = ''
      echo "3 1" > /sys/bus/netdevsim/new_device
      echo "4 1" > /sys/bus/netdevsim/new_device
      udevadm wait --timeout 30 /sys/class/net/usb0 /sys/class/net/client-usb

      # netdevsim turns multicast off, and mDNS needs it
      ${pkgs.iproute2}/bin/ip link set usb0 multicast on
      ${pkgs.iproute2}/bin/ip link set client-usb multicast on

      # Plugs the cable between them, each end given by its netns
      exec 3</proc/self/ns/net
      echo "3:$(cat /sys/class/net/usb0/ifindex) 3:$(cat /sys/class/net/client-usb/ifindex)" \
        > /sys/bus/netdevsim/link_device
    '';
  };
}
