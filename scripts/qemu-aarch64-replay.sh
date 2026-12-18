#!/bin/sh
# Run the cross-compiled aarch64 tickmatch_replay under qemu-user so tools that
# expect a single executable path (the Python regression suite) can drive it:
#   TICKMATCH_REPLAY=$PWD/scripts/qemu-aarch64-replay.sh make -C client ...
root=$(cd "$(dirname "$0")/.." && pwd)
exec qemu-aarch64 -L "${AARCH64_SYSROOT:-/usr/aarch64-linux-gnu}" "$root/build/aarch64/apps/tickmatch_replay" "$@"
