#!/usr/bin/env python3
"""Print one JSON object for the best paired KDE Connect device."""

import json
import subprocess

DEST = "org.kde.kdeconnect"
DEV_IFACE = "org.kde.kdeconnect.device"
BAT_IFACE = "org.kde.kdeconnect.device.battery"


def call(args):
    result = subprocess.run(
        ["busctl", "--user", "--json=short", *args],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return None
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return None


def strings(node):
    if isinstance(node, str):
        return [node]
    if isinstance(node, list):
        found = []
        for item in node:
            found.extend(strings(item))
        return found
    if isinstance(node, dict) and "data" in node:
        return strings(node["data"])
    return []


def props(node):
    data = node.get("data") if isinstance(node, dict) else None
    if not data:
        return {}
    blob = data[0] if isinstance(data, list) else data
    if not isinstance(blob, dict):
        return {}
    out = {}
    for key, value in blob.items():
        out[key] = value.get("data") if isinstance(value, dict) and "data" in value else value
    return out


def get_all(path, iface):
    node = call([
        "call", DEST, path, "org.freedesktop.DBus.Properties", "GetAll", "s", iface,
    ])
    return props(node) if node else {}


def main():
    listed = call([
        "call", DEST, "/modules/kdeconnect", "org.kde.kdeconnect.daemon", "devices",
    ])
    best = None
    for dev in strings(listed):
        path = f"/modules/kdeconnect/devices/{dev}"
        info = get_all(path, DEV_IFACE)
        if not info.get("isPaired"):
            continue
        battery = get_all(path + "/battery", BAT_IFACE)
        charge = battery.get("charge")
        item = {
            "id": dev,
            "name": info.get("name") or dev,
            "reachable": bool(info.get("isReachable")),
            "type": info.get("type") or "",
            "charge": charge if isinstance(charge, int) else None,
            "charging": bool(battery.get("isCharging")),
        }
        rank = (1 if item["reachable"] else 0, 1 if item["type"] == "phone" else 0)
        if best is None or rank > best[0]:
            best = (rank, item)
    print(json.dumps(best[1] if best else {}))


if __name__ == "__main__":
    main()
