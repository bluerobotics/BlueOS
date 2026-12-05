#!/usr/bin/env bash
# Runs as root before BlueOS starts. Makes the host look like a Pi 4 with a Navigator: the forwarders create the I2C and
# SPI devices, the rest are the files the firmware and BlueOS read. Usage: setup.sh BUILD_DIR RUN_DIR
set -euo pipefail
BUILD=$1
RUN=$2
STATE=/var/lib/vnav
mkdir -p "$STATE"
export VNAV_HOST=127.0.0.1 VNAV_PORT=5770

# The arm64 runners boot with ACPI and have no /proc/device-tree, the firmware reads soc/ranges (Pi 4 value) from it
mkdir -p /run/vnav-dt/soc
printf '\x7e\x00\x00\x00\x00\x00\x00\x00\xfe\x00\x00\x00\x01\x80\x00\x00' > /run/vnav-dt/soc/ranges
if lsmod | grep -q '^dtlink'; then :
elif [ -e /proc/device-tree ]; then
    echo "/proc/device-tree exists, so the dtlink module is not loaded" >&2
else
    insmod "$BUILD/dtlink.ko"
    touch "$STATE/dtlink"
fi

modprobe cuse
DEVICES="i2c-1 i2c-4 i2c-6 spidev0.0 spidev1.1 spidev1.2"
for dev in $DEVICES; do
    [ ! -e "/dev/$dev" ] || { echo "/dev/$dev exists, this is not a host without a Navigator" >&2; exit 1; }
done
: > "$STATE/forwarder.pids"
start() {
    local name=$1
    shift
    # CUSE must run single-threaded: the forwarder shares one socket and one buffer between requests
    setsid nohup "$BUILD/vnav-forwarder" "$@" -s -f > "$RUN/forwarder-$name.log" 2>&1 < /dev/null &
    echo $! >> "$STATE/forwarder.pids"
}
start i2c-1 i2c 1
start i2c-4 i2c 4
start i2c-6 i2c 6
start spidev0.0 spi 0 0
start spidev1.1 spi 1 1
start spidev1.2 spi 1 2
for _ in $(seq 50); do
    missing=0
    for dev in $DEVICES; do [ -e "/dev/$dev" ] || missing=1; done
    [ $missing = 0 ] && break
    sleep 0.2
done
[ $missing = 0 ] || { echo "the forwarders did not create $DEVICES" >&2; exit 1; }

# The firmware maps the GPIO registers at 0xfe200000 of /dev/mem. The memory is a loop device on a sparse file, because
# a 32-bit process cannot open a regular file that long (EOVERFLOW). Its node lives here and not in /dev: devtmpfs is
# mounted noexec, which stops the firmware from mapping the device with PROT_EXEC.
# The tests drive the input pins by writing the node, so the user who started the target owns it
truncate -s $((0xfe201000)) "$STATE/mem.img"
LOOP=$(losetup --find --show "$STATE/mem.img")
echo "$LOOP" > "$STATE/loop"
mknod "$STATE/mem" b $((0x$(stat -c %t "$LOOP"))) $((0x$(stat -c %T "$LOOP")))
chown "${SUDO_UID:-0}" "$STATE/mem"
if ! mountpoint -q /dev/mem; then
    mount --bind "$STATE/mem" /dev/mem
    touch "$STATE/devmem"
fi

{ cat /proc/cpuinfo; printf 'Hardware\t: BCM2711\nRevision\t: d03115\nModel\t\t: Raspberry Pi 4 Model B Rev 1.5\n'; } \
    > "$STATE/cpuinfo"

# blueos_startup_update.py reboots a real Pi once for its patches, and skips them when this file exists
mkdir -p /root/.config/blueos
touch /root/.config/blueos/.boot_loop_detector
# ardupilot_manager does not create the firmware log directory
mkdir -p /root/.config/blueos/ardupilot-manager/firmware/logs

# ardupilot_manager only checks that the serial ports of the Navigator exist
for n in 1 2 3 4 5; do [ -e "/dev/ttyAMA$n" ] || ln -s null "/dev/ttyAMA$n"; done
