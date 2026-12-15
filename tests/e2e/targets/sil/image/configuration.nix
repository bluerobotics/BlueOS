{ modulesPath, ... }:
{
  imports = [
    (modulesPath + "/profiles/qemu-guest.nix")
    ./network
  ];

  system.stateVersion = "26.05";
  networking.hostName = "blueos";
  boot.kernelParams = [ "console=ttyS0" ];
  virtualisation.diskSize = 8 * 1024;

  networking.networkmanager.enable = true;
  networking.networkmanager.unmanaged = [
    "interface-name:eth0"
    "interface-name:usb0"
    "interface-name:uap0"
    "interface-name:ap0"
  ];

  users.users.pi = {
    isNormalUser = true;
    initialPassword = "raspberry";
    extraGroups = [ "wheel" "docker" ];
  };
  security.sudo.wheelNeedsPassword = false;
  services.openssh.enable = true;
  # The Pi's own avahi, as BlueOS' install/network/avahi.sh sets it up, answering on every interface next to beacon
  services.avahi = {
    enable = true;
    hostName = "blueos-avahi";
    wideArea = true;
    publish.enable = true;
    publish.addresses = true;
    # A copy of install/network/blueos.service, out of the image build's reach
    extraServiceFiles.blueos = ''
      <?xml version="1.0" standalone='no'?>
      <!DOCTYPE service-group SYSTEM "avahi-service.dtd">

      <service-group>
        <name replace-wildcards="yes">%h</name>
        <service>
          <type>_http._tcp</type>
          <port>80</port>
        </service>
        <service>
          <type>_mavlink._udp</type>
          <port>14550</port>
          <txt-record>name=ArduSub</txt-record>
        </service>
      </service-group>
    '';
  };

  virtualisation.docker.enable = true;
  virtualisation.docker.daemon.settings.features.containerd-snapshotter = false;
  networking.firewall.allowedTCPPorts = [ 80 ];
  # Set on a Pi by BlueOS' startup patches
  boot.kernel.sysctl."net.ipv4.conf.all.ignore_routes_with_linkdown" = 1;
  # Like a Pi, which accepts packets on any interface, as eth0 and wlan0 can share a network
  networking.firewall.checkReversePath = false;

  systemd.tmpfiles.rules = [
    "d /etc/blueos 0755 root root -"
    "d /usr/blueos/bin 0755 root root -"
    "d /usr/blueos/extensions 0755 root root -"
    "d /usr/blueos/userdata 0755 root root -"
    "d /var/logs/blueos 0755 root root -"
    "f /etc/dhcpcd.conf 0644 root root -"
    "f /etc/resolv.conf.host 0644 root root -"
  ];
}
