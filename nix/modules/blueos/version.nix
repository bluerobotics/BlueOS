{
  config,
  lib,
  ...
}:
let
  cfg = config.services.blueos;

  gitDescribe = cfg.gitDescribe;

  release = {
    inherit (cfg) version revision channel;
  }
  // lib.optionalAttrs (cfg.container.containerImage != null) {
    # The image this generation ships. Two generations can boot the same kernel
    # and still carry different BlueOS, and the store holding it is replaced
    # rather than patched, so the update service needs this to know a reboot is
    # owed for a change the kernel files cannot show.
    container = cfg.container.containerImage;
  };
in
{
  config = lib.mkIf cfg.enable {
    system.nixos.label = lib.mkForce "blueos-${gitDescribe}-${config.system.nixos.version}";

    system.configurationRevision = lib.mkDefault cfg.revision;

    environment.etc."blueos/release.json".text = builtins.toJSON release;

    environment.variables.GIT_DESCRIBE_TAGS = lib.mkDefault gitDescribe;
  };
}
