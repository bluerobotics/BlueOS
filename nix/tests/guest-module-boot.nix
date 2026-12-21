{ pkgs, ... }:
let
  # The published images the guest image ships, so the baked-store path is
  # exercised with real archives.
  release = pkgs.callPackage ../packages/blueos-release { };
in
pkgs.testers.runNixOSTest {
  name = "guest-module-boot";

  # Imports the shipping module, with the two Pi-only pieces stubbed so the
  # units can run on x86: the SD-image module (guest.nix sets storePaths on it)
  # and the nixos-hardware Pi option guest.nix forces U-Boot through.
  nodes.machine =
    { lib, modulesPath, ... }:
    {
      imports = [
        (modulesPath + "/installer/sd-card/sd-image.nix")
        ../modules/blueos/guest.nix
        {
          options.hardware.raspberry-pi.firmware.uboot.package = lib.mkOption {
            type = lib.types.package;
            default = pkgs.ubootRaspberryPi4;
          };
        }
      ];

      config = {
        # The test framework sets this at the same priority host.nix uses for
        # the empty hostname BlueOS expects.
        networking.hostName = lib.mkForce "";
        # The test framework forces this to "test" and so does version.nix;
        # a higher priority is what settles the two.
        system.nixos.label = lib.mkOverride 10 "guest-test";
        boot.loader.grub.enable = lib.mkForce false;
        boot.loader.generic-extlinux-compatible.enable = lib.mkForce false;
        sdImage.compressImage = false;
        image.baseName = "guest-test";

        services.blueos = {
          enable = true;
          board = "pi4";
          raspberryPi.enable = false;
          container.tag = "master";
          # The prebuilt release archives, so this exercises the baked-store
          # path: the module synthesizes the squashfs and the mount unit puts
          # it in place before Podman starts.
          container.images = release.images;
        };

        virtualisation.diskSize = 8192;
        environment.systemPackages = [
          pkgs.squashfsTools
          pkgs.jq
        ];
      };
    };

  testScript = ''
    machine.start()
    machine.wait_for_unit("multi-user.target")

    def probe(label, cmd):
        status, out = machine.execute(cmd)
        print(f"PROBE {label}: rc={status}\n{out}")
        return out

    probe("podman-socket", "systemctl is-active podman.socket")
    probe("docker-api", "docker version --format '{{.Server.Version}}'")
    probe("storage-dropin-dir", "ls -la /etc/containers/ 2>&1")
    probe(
        "storage-dropin",
        "cat /etc/containers/storage.rootful.conf.d/10-nixos-rootful.conf 2>&1",
    )
    probe(
        "podman-sees-store",
        "podman images --format '{{.Repository}}:{{.Tag}} r/o={{.ReadOnly}}' 2>&1",
    )
    probe("store-mounted", "mountpoint /run/blueos-store; ls /run/blueos-store")
    probe("rw-store-bytes", "du -sB1 /var/lib/containers/storage | cut -f1")
    probe("rw-layer-content", "for d in /var/lib/containers/storage/overlay/*/diff; do echo \"$d: $(ls -A \"$d\" | wc -l)\"; done")
    probe("store-unit", "systemctl show blueos-podman-store.service -p ActiveState -p Result")
    probe("bootstrap-unit", "systemctl show blueos-bootstrap.service -p ActiveState -p Result")
    probe("startup-tag", "jq -r .core.tag /root/.config/blueos/bootstrap/startup.json")
    probe("startup-environment", "jq -c .core.environment /root/.config/blueos/bootstrap/startup.json")
    probe("release-json", "cat /etc/blueos/release.json")
    probe("applied-generation", "cat /var/lib/blueos/updates/applied-generation")
    probe("generation-marker-matches", "test \"$(readlink -f /run/current-system)\" = \"$(cat /var/lib/blueos/updates/applied-generation)\"")
    probe("boot-health-unit", "systemctl show blueos-boot-health.service -p ActiveState -p Result")
    probe("rollback-timer", "systemctl show blueos-rollback.timer -p ActiveState")
    probe("bootcount", "ls -la /boot/firmware/bootcount 2>&1; cat /boot/firmware/bootcount 2>/dev/null | od -An -c | head -1")
    probe("good-conf", "ls -la /boot/extlinux/good.conf 2>&1; head -2 /boot/extlinux/good.conf 2>/dev/null")
    probe("ordering", "systemctl show podman.service -p After | tr ' ' '\n' | grep -c blueos-podman-store")
  '';
}
