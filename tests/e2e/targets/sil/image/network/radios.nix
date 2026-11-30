{ lib, pkgs, ... }:
{
  # Simulated wifi radios: wlan0 is BlueOS', wlan1 the client PC's and wlan2 to wlan5 the router's
  boot.kernelModules = [ "mac80211_hwsim" ];
  boot.extraModprobeConfig = ''
    options mac80211_hwsim radios=6 channels=2
    options cfg80211 ieee80211_regdom=US
  '';
  hardware.wirelessRegulatoryDatabase = true;
  environment.systemPackages = with pkgs; [ hostapd iw ];

  # hwsim creates every radio in BlueOS' netns, and the router and client PC ones only move out when their containers
  # start, so NetworkManager must not take them meanwhile
  networking.networkmanager.unmanaged = map (i: "interface-name:wlan${toString i}") (lib.range 1 5);

  # NixOS' udev rule restarts wpa_supplicant when a wifi interface is added or removed. NetworkManager then drops wlan0
  # for a few seconds, failing BlueOS' scans each time it creates or removes uap0. A Pi has no such rule
  systemd.services.wpa_supplicant.unitConfig.RefuseManualStop = true;
}
