#!/usr/bin/env python3
"""DDC/CI brightness for external monitors.

Reads and writes VCP 0x10 on displays that answer DDC. Skips displays
ddcutil marks invalid. Does not touch keyboard or network LEDs.

    monitor-brightness.py get
    monitor-brightness.py set <display> <percent> <max>
"""

from __future__ import annotations

import json
import re
import subprocess
import sys

def run(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["ddcutil", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def monitor_name(raw: str) -> str:
    parts = [part.strip() for part in raw.split(":") if part.strip()]
    if len(parts) >= 2:
        return parts[1]
    return parts[0] if parts else "Monitor"


def parse_detect(text: str) -> list[dict]:
    found = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        match = re.match(r"Display\s+(\d+)\b", lines[0])
        if not match:
            continue
        name = f"Display {match.group(1)}"
        for line in lines:
            mon = re.search(r"Monitor:\s*(.+)", line)
            if mon:
                name = monitor_name(mon.group(1))
        found.append({"display": int(match.group(1)), "name": name})
    return found


def parse_vcp(text: str) -> tuple[int, int] | None:
    brief = re.search(r"VCP\s+10\s+C\s+(\d+)\s+(\d+)", text)
    if brief:
        return int(brief.group(1)), int(brief.group(2))
    long = re.search(
        r"current value\s*=\s*(\d+).*max value\s*=\s*(\d+)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if long:
        return int(long.group(1)), int(long.group(2))
    return None


def read_monitors() -> list[dict]:
    detected = run(["detect", "--brief"], 12)
    monitors = []
    for mon in parse_detect(detected.stdout):
        reading = run(["getvcp", "10", "--display", str(mon["display"]), "--brief"], 8)
        parsed = parse_vcp(reading.stdout)
        if reading.returncode != 0 or parsed is None:
            continue
        current, maximum = parsed
        if maximum <= 0:
            continue
        monitors.append({
            "display": mon["display"],
            "name": mon["name"],
            "percent": round(current * 100 / maximum),
            "max": maximum,
        })
    return monitors


def write_brightness(display: int, percent: int, maximum: int) -> None:
    percent = max(0, min(100, percent))
    maximum = max(1, maximum)
    raw = max(0, min(maximum, round(percent / 100 * maximum)))
    result = run(
        ["setvcp", "10", str(raw), "--display", str(display), "--noverify"],
        8,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip() or "ddcutil setvcp failed"
        raise RuntimeError(detail.splitlines()[-1])


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "get":
        try:
            monitors = read_monitors()
        except (OSError, subprocess.TimeoutExpired):
            monitors = []
        json.dump({"monitors": monitors}, sys.stdout)
        sys.stdout.write("\n")
        return 0
    if len(argv) >= 5 and argv[1] == "set":
        try:
            write_brightness(int(argv[2]), int(argv[3]), int(argv[4]))
        except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        return 0
    print("usage: monitor-brightness.py get | set <display> <percent> <max>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
