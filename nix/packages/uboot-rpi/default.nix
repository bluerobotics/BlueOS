# U-Boot for the Raspberry Pis.
#
# Three deviations from nixpkgs' ubootRaspberryPiAarch64:
#
#   - preboot is dropped. rpi_arm64_defconfig sets
#     PREBOOT="pci enum; usb start;", and main_loop runs preboot before the
#     bootdelay and before any boot target is tried, so USB and PCI enumeration
#     is paid on every boot even though the card boots from mmc. boot_targets is
#     "mmc usb pxe dhcp" with mmc first, so the USB path is still reached when
#     the card itself has nothing bootable.
#
#   - bootdelay is 1 rather than 2. It is dead time before `bootflow scan`
#     starts, and 1 still leaves the autoboot interruptible.
#
#   - with `bootcount`, the boot count limit is enabled so a generation that
#     never reaches userspace can be abandoned by the bootloader alone. nixpkgs'
#     ubootRaspberryPiAarch64 has no bootcount support. rollback.nix is what
#     arms the counter: it writes the good.conf altbootcmd boots, and the
#     bootcount file.
#
# The counter lives in a file on the firmware FAT partition rather than in the
# U-Boot environment, so a failed FAT write cannot corrupt the environment the
# board needs to boot. Upstream's driver initializes upgrade_available to 1
# and, when the file cannot be read, leaves that default in place and writes a
# new file on the way to bootcmd. A newly flashed card has neither the file
# nor good.conf, so each power cycle grows the counter; the fourth passes
# bootlimit and altbootcmd tries to sysboot a file that is not there. The
# initializer is forced to 0. A missing file stays missing, and U-Boot counts
# only after rollback.nix writes an armed record.
{
  lib,
  ubootRaspberryPiAarch64,
  bootcount ? true,
}:
ubootRaspberryPiAarch64.overrideAttrs (old: {
  pname = if bootcount then "uboot-rpi-bootcount" else "uboot-rpi";

  # Upstream's 1 rewrites a missing file as armed. 0 leaves the file missing.
  postPatch =
    (old.postPatch or "")
    + lib.optionalString bootcount ''
      substituteInPlace drivers/bootcount/bootcount_fs.c \
        --replace-fail 'static u8 upgrade_available = 1;' 'static u8 upgrade_available = 0;'
    '';

  # buildUBoot appends extraConfig to .config without running olddefconfig, and
  # the bootcount backend is a choice: the generic default has to be deselected
  # explicitly or the two entries collide.
  extraConfig =
    (old.extraConfig or "")
    + ''
      CONFIG_PREBOOT=""
      CONFIG_BOOTDELAY=1
    ''
    + lib.optionalString bootcount ''
      CONFIG_BOOTCOUNT_LIMIT=y
      # CONFIG_BOOTCOUNT_GENERIC is not set
      CONFIG_BOOTCOUNT_FS=y
      CONFIG_FAT_WRITE=y
      CONFIG_BOOTCOUNT_BOOTLIMIT=3
      CONFIG_BOOTCOUNT_ALTBOOTCMD="sysboot mmc 0:2 ext2 ''${pxefile_addr_r} /boot/extlinux/good.conf"
      CONFIG_SYS_BOOTCOUNT_FS_NAME="/bootcount"
      # BOOTCOUNT_FS has no default address. The driver maps the counter through
      # it before writing; 0x05500000 is pxefile_addr_r, which sysboot does not
      # touch until after the boot count has been read and reset.
      CONFIG_SYS_BOOTCOUNT_ADDR=0x05500000
    '';
})
