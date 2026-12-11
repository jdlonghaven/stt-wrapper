#!/usr/bin/env python3
"""list_mics.py — show the input devices stt_server.py can use.

Windows reports each mic once per host API, and MME truncates device names
to 31 characters; this collapses those duplicates (keeping the longest
name), hides the system mapper devices, and marks the system default input
with '*'. install.ps1 uses this to let you pick a microphone; you can also
run it directly:

    python list_mics.py
"""
import re
import sounddevice as sd

# Aggregate/mapper devices, not real microphones
META = re.compile(r"^(Microsoft Sound Mapper|Primary Sound)\b", re.IGNORECASE)


def main():
    devices = sd.query_devices()
    default_idx = sd.default.device[0]
    default_name = None
    if default_idx is not None and 0 <= default_idx < len(devices):
        default_name = devices[default_idx]["name"]

    names, seen = [], set()
    for dev in devices:
        name = dev["name"]
        if dev["max_input_channels"] > 0 and not META.match(name) and name not in seen:
            seen.add(name)
            names.append(name)

    # Drop names that are just truncated versions of a longer name.
    for name in names:
        if any(other != name and other.startswith(name) for other in names):
            continue
        mark = "*" if default_name and (
            name == default_name
            or name.startswith(default_name)
            or default_name.startswith(name)
        ) else " "
        print(f"{mark} {name}")


if __name__ == "__main__":
    main()