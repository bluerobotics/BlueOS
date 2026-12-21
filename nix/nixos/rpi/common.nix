{
  config,
  lib,
  pkgs,
  ubootPackage,
  sdImageModule,
  ...
}:
let
  inherit (lib) mkDefault mkForce;

  install = "${config.services.blueos.source}/install";

  swapSize = 1024;

  firmware = pkgs.runCommand "raspberrypifw-navigator" { nativeBuildInputs = [ pkgs.dtc ]; } ''
    cp -r ${pkgs.raspberrypifw} $out
    chmod -R u+w $out
    dtc -@ -Hepapr -I dts -O dtb \
      -o $out/share/raspberrypi/boot/overlays/spi0-led.dtbo \
      ${install}/overlays/spi0-led.dts
    dtc -@ -Hepapr -I dts -O dtb \
      -o $out/share/raspberrypi/boot/overlays/navigator-eeprom.dtbo \
      ${install}/overlays/navigator-eeprom.dts
  '';
in
{
  imports = [ sdImageModule ];

  hardware.raspberry-pi.firmware = {
    # Note: With this option, every switch rewrites the firmware
    # partition, including config.txt, bootcode.bin, and all dtbs
    enable = mkDefault true;
    package = mkDefault firmware;
    uboot.enable = mkDefault true;
    uboot.package = mkDefault ubootPackage;
  };

  # The SD-image module sets hardware.enableAllHardware, which switches on the
  # whole nixpkgs firmware set. linux-firmware alone is most of a gigabyte and
  # none of it is for hardware on these boards; what the brcmfmac and bluetooth
  # drivers load is the Broadcom blobs, which nixos-hardware already adds for
  # the Pi 3/4/5 wireless chips.
  hardware.enableRedistributableFirmware = mkForce false;

  hardware.wirelessRegulatoryDatabase = mkDefault true;

  fileSystems."/boot/firmware".options = mkForce [ "nofail" ];

  boot.loader.timeout = mkDefault 1;

  sdImage = {
    populateRootCommands = ''
      mkdir -p ./files/boot
      ${config.boot.loader.generic-extlinux-compatible.populateCmd} -c ${config.system.build.toplevel} -d ./files/boot
    '';
    compressImage = mkDefault true;
    firmwareSize = mkDefault 512;
  };

  image.baseName = mkDefault "blueos-${config.services.blueos.board}-${config.services.blueos.gitDescribe}";

  boot.supportedFilesystems = mkForce [
    "vfat"
    "ext4"
  ];
  boot.zfs.forceImportRoot = mkDefault false;

  boot.initrd.allowMissingModules = mkDefault true;

  boot.zswap.enable = true;

  # The upstream script derives the partition number with
  # `lsblk -npo MAJ:MIN | awk -F: '{print $2}'`, but lsblk pads that column to the
  # header width, so the value is "2  " and sfdisk rejects it. The unit then fails,
  # the root filesystem keeps the 16 MiB of slack make-ext4-fs leaves, and
  # everything that writes during boot runs out of space: tmpfiles cannot create
  # /var/empty, so sshd refuses to start. The kernel already publishes the number,
  # with no padding and no udev dependency.
  #
  # TODO: Remove once <https://github.com/NixOS/nixpkgs/pull/590509> is upstreamed
  systemd.services.expand-root-partition.script = mkForce ''
    rootPart=$(${pkgs.util-linux}/bin/findmnt -n -o SOURCE /)
    bootDevice=$(${pkgs.util-linux}/bin/lsblk -npo PKNAME "$rootPart")
    partNum=$(< "/sys/class/block/''${rootPart##*/}/partition")

    echo ",+," | ${pkgs.util-linux}/bin/sfdisk -N"$partNum" --no-reread "$bootDevice"
    ${pkgs.parted}/bin/partprobe
    ${pkgs.e2fsprogs}/bin/resize2fs "$rootPart"
  '';

  # tmpfiles and the expansion are both only ordered against local-fs.target, so
  # on a first boot tmpfiles can run while the filesystem still has those 16 MiB
  # and fail on the first directory it creates. Expansion exits successfully when
  # it is skipped (its ConditionPathExists no longer matches), so this adds an
  # ordering edge without making tmpfiles depend on a first boot.
  systemd.services.systemd-tmpfiles-setup.after = [ "expand-root-partition.service" ];

  swapDevices = [
    {
      device = "/var/swapfile";
      size = swapSize;
      priority = 10;
    }
  ];

  # Use fallocate instead of dd to reserve the swap contents
  # TODO: Remove once <https://github.com/NixOS/nixpkgs/pull/589996> is upstreamed
  systemd.services.mkswap-var-swapfile.script = mkForce ''
    if [[ "$(stat -c %s "$DEVICE" 2>/dev/null)" != "$(( ${toString swapSize} * 1024 * 1024 ))" ]]; then
      ${pkgs.util-linux}/bin/fallocate -l ${toString swapSize}M "$DEVICE"
      ${pkgs.util-linux}/bin/mkswap -L blueos-swap "$DEVICE"
    fi
  '';

  services.blueos = {
    enable = mkDefault true;
  };

  documentation.enable = mkDefault false;

  # Do not modify this!
  system.stateVersion = "25.11";
}
