#!/bin/sh
# Open a virtual phone, drawn by the NVIDIA GPU: ./emu.sh nord6   or   ./emu.sh vivo_t4
# Left to itself the emulator distrusts this laptop's drivers and draws on the CPU (4+ cores, very slow).
[ -n "$1" ] || { echo "Which one? nord6 or vivo_t4"; exit 1; }
avd=$1; shift
export __NV_PRIME_RENDER_OFFLOAD=1 __GLX_VENDOR_LIBRARY_NAME=nvidia __VK_LAYER_NV_optimus=NVIDIA_only
exec "${ANDROID_HOME:-$HOME/Android/Sdk}/emulator/emulator" -avd "$avd" -gpu host "$@"
