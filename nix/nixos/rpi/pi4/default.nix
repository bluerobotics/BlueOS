# Raspberry Pi 4 / CM4 with a Navigator hat, mirroring install/boards/bcm_27xx.sh

{
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkDefault;
in
{
  imports = [ ../common.nix ];

  # Written as a whole because blueos_startup_update compares the [pi4] section against
  # the install script's output on every boot and restarts the vehicle when they differ.
  # See ../config-txt.nix for why settings and deviceTreeOverlays cannot express it. The
  # list below is the insertion loop of the install script, in its order.
  hardware.raspberry-pi.configtxt.file = import ../config-txt.nix {
    inherit lib pkgs;
    board = "pi4";
    navigator = [
      "dtoverlay="
      "dtparam=i2c_vc=on"
      "dtparam=i2c_arm_baudrate=1000000"
      "dtparam=spi=on"
      "dtoverlay=uart1"
      "dtoverlay=uart3"
      "dtoverlay=uart4"
      "dtoverlay=uart5"
      "dtoverlay=i2c1"
      "dtoverlay=i2c4,pins_6_7,baudrate=1000000"
      "dtoverlay=i2c6,pins_22_23,baudrate=400000"
      "dtoverlay=navigator-eeprom"
      "dtoverlay=spi0-led"
      "dtoverlay=spi1-3cs"
      "dtoverlay=dwc2,dr_mode=otg"
      "enable_uart=1"
      "gpio=11,24,25=op,pu,dh"
      "gpio=37=op,pd,dl"
      "dtoverlay="
    ];
  };

  hardware.i2c.enable = mkDefault true;

  boot.kernelParams = [ "8250.nr_uarts=1" ];

  boot.kernelModules = [
    "i2c-dev"
    "i2c-bcm2835"
    "bcm2835-v4l2"
    "dwc2"
    "g_ether"
    "slcan"
  ];
}
