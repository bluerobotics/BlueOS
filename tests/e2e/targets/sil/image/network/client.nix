{ pkgs, ... }:
{
  # A PC plugged into the router's switch, next to the vehicle.
  containers.client = {
    autoStart = true;
    privateNetwork = true;
    config = {
      system.stateVersion = "26.05";
      environment.systemPackages = [ pkgs.curl ];
      # The tests plug the cable in, so NetworkManager must not connect it on its own
      networking.networkmanager = {
        enable = true;
        settings.main.no-auto-default = "*";
      };
    };
  };

  # The router container creates the client cable
  systemd.services."container@client" = {
    after = [ "container@router.service" ];
    bindsTo = [ "container@router.service" ];
    postStart = ''
      ${pkgs.iproute2}/bin/ip link set client netns "$(${pkgs.systemd}/bin/machinectl show client -p Leader --value)"
    '';
  };
}
