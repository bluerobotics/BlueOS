{ pkgs, ... }:
{
  # A PC plugged into the router's switch, next to the vehicle, with a wifi radio.
  containers.client = {
    autoStart = true;
    privateNetwork = true;
    # NetworkManager's wpa_supplicant refuses to start without it
    allowedDevices = [ { node = "/dev/rfkill"; modifier = "rw"; } ];
    bindMounts."/dev/rfkill" = { hostPath = "/dev/rfkill"; isReadOnly = false; };
    config = {
      system.stateVersion = "26.05";
      environment.systemPackages = [ pkgs.curl ];
      # The tests plug the cable in, so NetworkManager must not connect it on its own
      networking.networkmanager = {
        enable = true;
        settings.main.no-auto-default = "*";
      };
      services.avahi = {
        enable = true;
        hostName = "client-pc";
        publish.enable = false;
      };
    };
  };

  # The router container creates the client cable
  systemd.services."container@client" = {
    after = [ "container@router.service" ];
    bindsTo = [ "container@router.service" ];
    postStart = ''
      leader="$(${pkgs.systemd}/bin/machinectl show client -p Leader --value)"
      ${pkgs.iproute2}/bin/ip link set client netns "$leader"
      ${pkgs.iw}/bin/iw phy "$(cat /sys/class/net/wlan1/phy80211/name)" set netns "$leader"
    '';
  };
}
