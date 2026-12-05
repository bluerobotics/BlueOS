#!/usr/bin/env bash
# Runs as root after the tests. Stops the processes setup.sh started and removes its files.
STATE=/var/lib/vnav
[ -f "$STATE/devmem" ] && umount /dev/mem
[ -f "$STATE/loop" ] && losetup --detach "$(cat "$STATE/loop")"
[ -f "$STATE/forwarder.pids" ] && xargs -r kill < "$STATE/forwarder.pids" 2> /dev/null
[ -f "$STATE/dtlink" ] && rmmod dtlink
rm -rf "$STATE" /run/vnav-dt /root/.config/blueos/.boot_loop_detector
for n in 1 2 3 4 5; do [ "$(readlink "/dev/ttyAMA$n")" = null ] && rm "/dev/ttyAMA$n"; done
exit 0
