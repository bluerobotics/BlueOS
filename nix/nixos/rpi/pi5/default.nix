# Raspberry Pi 5 with a Navigator hat, mirroring install/boards/bcm_2712.sh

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

  # Written as a whole because blueos_startup_update compares the [pi5] section against the
  # install script's output on every boot and restarts the vehicle when they differ. See
  # ../config-txt.nix for why settings and deviceTreeOverlays cannot express it. The list
  # below is the insertion loop of the install script, in its order.
  hardware.raspberry-pi.configtxt.file = import ../config-txt.nix {
    inherit lib pkgs;
    board = "pi5";
    navigator = [
      "dtoverlay="
      "dtparam=i2c_arm=on"
      "dtparam=spi=on"
      "dtoverlay=uart0-pi5"
      "dtoverlay=uart3-pi5"
      "dtoverlay=uart4-pi5"
      "dtoverlay=uart2-pi5"
      "dtoverlay=i2c1"
      "dtoverlay=i2c3-pi5,baudrate=400000"
      "dtoverlay=i2c-gpio,i2c_gpio_sda=22,i2c_gpio_scl=23,bus=6,i2c_gpio_delay_us=0"
      "dtoverlay=spi0-led"
      "dtoverlay=spi1-3cs"
      "dtoverlay=dwc2,dr_mode=peripheral"
      "enable_uart=1"
      "gpio=11,24,25=op,pu,dh"
      "gpio=37=op,pd,dl"
      "dtoverlay="
    ];
  };

  hardware.i2c.enable = mkDefault true;

  boot.kernelModules = [
    "i2c-dev"
    "i2c-bcm2835"
    "bcm2835-v4l2"
    "dwc2"
    "g_ether"
    "slcan"
  ];
}
