#!/usr/bin/env bash
# Builds the virtual Navigator into tests/e2e/.cache/vnav: the SITL with the chip models, the forwarder and the dtlink
# module. Needs gcc (and gcc-arm-linux-gnueabihf for the 32-bit client), libfuse3-dev, pkg-config, the kernel headers,
# python3-venv and the ArduPilot build packages.
# The SITL build is skipped when .cache/vnav/ardusub exists: delete it after a change in sitl/.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="$HERE/../../.cache/vnav"
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"

gcc -O2 -Wall -o "$OUT/vnav-forwarder" "$HERE/native/vnav-forwarder.c" $(pkg-config --cflags --libs fuse3)
gcc -O2 -Wall -o "$OUT/bench" "$HERE/native/bench.c"
# The same checks as a 32-bit client: the kernel sends it the compat ioctls
if command -v arm-linux-gnueabihf-gcc > /dev/null; then
    arm-linux-gnueabihf-gcc -static -O2 -Wall -o "$OUT/bench32" "$HERE/native/bench.c"
fi
make -C "$HERE/native/dtlink"
cp "$HERE/native/dtlink/dtlink.ko" "$OUT/"

[ -x "$OUT/ardusub" ] && exit
COMMIT="$(cat "$HERE/sitl/ARDUPILOT_COMMIT")"
AP="$OUT/ardupilot"
rm -rf "$AP"
git init -q "$AP"
git -C "$AP" fetch -q --depth 1 https://github.com/ArduPilot/ardupilot "$COMMIT"
git -C "$AP" checkout -q FETCH_HEAD
git -C "$AP" submodule update -q --init --recursive --depth 1
for patch in "$HERE"/sitl/patches/*.patch; do
    git -C "$AP" -c user.name=e2e -c user.email=e2e@localhost am -q "$patch"
done
python3 -m venv "$OUT/venv"
"$OUT/venv/bin/pip" install -q empy==3.3.4 future==1.0.0 pexpect==4.9.0
cd "$AP"
PATH="$OUT/venv/bin:$PATH" python ./waf configure --board sitl --define=AP_SIM_VNAV_BRIDGE_ENABLED=1
PATH="$OUT/venv/bin:$PATH" python ./waf sub
cp build/sitl/bin/ardusub Tools/autotest/default_params/sub.parm "$OUT/"
