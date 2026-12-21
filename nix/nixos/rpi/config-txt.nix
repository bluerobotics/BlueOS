# config.txt for a Navigator board, in the shape install/boards/*.sh leaves it.
#
# blueos_startup_update reads the board section back on every boot and restarts the vehicle
# whenever its own rendering of it differs, so the Navigator lines have to be the ones the
# install scripts insert, in that order, with a bare dtoverlay= opening and closing each
# overlay scope. hardware.raspberry-pi.configtxt cannot render that: an overlay's parameters
# always become separate dtparam= lines, and the patcher matches the whole line, so it only
# accepts `dtoverlay=i2c4,pins_6_7,baudrate=1000000` with the parameters attached. Both
# boards therefore replace the whole rendered file through the `file` option, and their
# `navigator` list is a transcription of the insertion loop of their install script.
#
# The [all] block is what config-txt-defaults.nix and the U-Boot settings in firmware.nix
# render, with three deliberate omissions:
#
#   - enable_uart, which belongs to the board section and which the patcher deletes from
#     everywhere else;
#   - the [cm4] otg_mode default;
#   - the [cm5] dwc2 overlay default.
#
# The last two name OTG modes that contradict the Navigator's, and a CM4 or CM5 runs these
# same files, so it would pick them up from its own section.
{
  lib,
  pkgs,
  board,
  navigator,
}:
pkgs.writeText "config.txt" (
  lib.concatStringsSep "\n" (
    [
      "[all]"
      "arm_64bit=1"
      "arm_boost=1"
      "camera_auto_detect=1"
      "disable_fw_kms_setup=1"
      "disable_overscan=1"
      "display_auto_detect=1"
      "dtparam=audio=on"
      "kernel=u-boot.bin"
      "max_framebuffers=2"
      "dtoverlay=vc4-kms-v3d"
      "dtoverlay="
      ""
      "[${board}]"
    ]
    ++ navigator
    ++ [ "" ]
  )
)
