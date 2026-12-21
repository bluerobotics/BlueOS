{
  imports = [ ./common.nix ];

  image.efiSupport = false;

  virtualisation = {
    podman = {
      enable = true;
      dockerCompat = true;
      dockerSocket.enable = true;
      defaultNetwork.settings.dns_enabled = true;
    };
    containers = {
      enable = true;
      containersConf.settings.engine = {
        compose_warning_logs = false;
        force_port_listen = true;
      };
      registries.settings.unqualified-search-registries = [ "docker.io" ];
    };
  };

  networking.firewall.allowedTCPPorts = [ 80 ];

  # Mount points the BlueOS containers bind to
  systemd.tmpfiles.rules = [
    "d /etc/blueos 0755 root root -"
    "d /usr/blueos/bin 0755 root root -"
    "d /usr/blueos/extensions 0755 root root -"
    "d /usr/blueos/userdata 0755 root root -"
    "d /var/logs/blueos 0755 root root -"
  ];
}
