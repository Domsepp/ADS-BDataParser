#!/usr/bin/env python3
import argparse
import math
import socket
import time
from collections import deque

import matplotlib.pyplot as plt

R_EARTH_KM = 6371.0088

def haversine_km(lat1, lon1, lat2, lon2):
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi/2)**2 + math.cos(phi1)*math.cos(phi2)*math.sin(dlmb/2)**2
    return 2 * R_EARTH_KM * math.asin(math.sqrt(a))

def bearing_deg(lat1, lon1, lat2, lon2):
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlmb = math.radians(lon2 - lon1)
    y = math.sin(dlmb) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlmb)
    brng = math.degrees(math.atan2(y, x))
    return (brng + 360) % 360

def safe_float(x):
    try:
        return float(x)
    except Exception:
        return None

def safe_int(x):
    try:
        return int(x)
    except Exception:
        return None

def parse_sbs_line(line):
    """
    Minimal SBS/BaseStation parser.
    We care most about MSG type 3 (airborne position) which includes lat/lon.
    Example: MSG,3,1,1,40621D,1,2026/01/19,14:30:00.000,2026/01/19,14:30:00.000,,35000,,,52.3,13.4,,,0,0,0,0
    Field indices (0-based):
      0 msgtype
      1 transmission type
      4 hex
      10 callsign
      11 altitude
      12 groundspeed
      13 track
      14 lat
      15 lon
      16 vertical rate
      17 squawk
      18 alert
      19 emergency
      20 spi
      21 onground
    """
    parts = line.strip().split(",")
    if len(parts) < 22:
        return None
    if parts[0] != "MSG":
        return None

    tx_type = parts[1]
    hexcode = parts[4].strip().upper()
    if not hexcode:
        return None

    callsign = parts[10].strip() if len(parts) > 10 else ""
    alt = safe_int(parts[11]) if len(parts) > 11 else None
    gs = safe_int(parts[12]) if len(parts) > 12 else None
    trk = safe_int(parts[13]) if len(parts) > 13 else None
    lat = safe_float(parts[14]) if len(parts) > 14 else None
    lon = safe_float(parts[15]) if len(parts) > 15 else None

    # tx_type "3" is usually the one with lat/lon, but other types may also carry data.
    return {
        "tx_type": tx_type,
        "hex": hexcode,
        "callsign": callsign,
        "alt": alt,
        "gs": gs,
        "trk": trk,
        "lat": lat,
        "lon": lon,
        "raw": parts,
    }

def main():
    ap = argparse.ArgumentParser(description="Radar-like display from SBS/BaseStation TCP (e.g. port 30003).")
    ap.add_argument("--host", default="192.168.1.109", help="Pi IP (default: 192.168.1.109)")
    ap.add_argument("--port", type=int, default=30003, help="SBS port (default: 30003)")
    ap.add_argument("--lat", type=float, required=True, help="Your latitude")
    ap.add_argument("--lon", type=float, required=True, help="Your longitude")
    ap.add_argument("--range-km", type=float, default=120.0, help="Radar range in km (default: 120)")
    ap.add_argument("--stale-sec", type=float, default=30.0, help="Drop aircraft if no update in N seconds (default: 30)")
    ap.add_argument("--max-labels", type=int, default=20, help="Max labels to draw (default: 20)")
    args = ap.parse_args()

    me_lat, me_lon = args.lat, args.lon

    # aircraft state keyed by hex
    # value: dict(lat, lon, callsign, alt, gs, trk, last_seen)
    ac = {}

    # set up plotting
    plt.ion()
    fig = plt.figure(figsize=(7, 7))
    ax = plt.subplot(111, projection="polar")
    ax.set_theta_zero_location("N")
    ax.set_theta_direction(-1)
    ax.set_rlim(0, args.range_km)
    ax.grid(True)

    status_msgs = deque(maxlen=5)

    def draw():
        ax.clear()
        ax.set_theta_zero_location("N")
        ax.set_theta_direction(-1)
        ax.set_rlim(0, args.range_km)
        ax.grid(True)
        ax.set_title(f"SBS Radar  |  {args.host}:{args.port}  |  range {args.range_km:.0f} km")

        # center marker
        ax.plot([0], [0], marker="o")
        ax.annotate("YOU", (0, 0), textcoords="offset points", xytext=(6, 6))

        now = time.time()

        # purge stale
        stale = [h for h, v in ac.items() if (now - v["last_seen"]) > args.stale_sec]
        for h in stale:
            del ac[h]

        pts = []
        for h, v in ac.items():
            if v.get("lat") is None or v.get("lon") is None:
                continue
            d_km = haversine_km(me_lat, me_lon, v["lat"], v["lon"])
            if d_km > args.range_km:
                continue
            brg = bearing_deg(me_lat, me_lon, v["lat"], v["lon"])
            theta = math.radians(brg)
            pts.append((d_km, theta, h, v))

        # draw points
        if pts:
            thetas = [p[1] for p in pts]
            rs = [p[0] for p in pts]
            ax.scatter(thetas, rs, s=25)

            # label closest N
            pts.sort(key=lambda x: x[0])
            for (d_km, theta, h, v) in pts[:args.max_labels]:
                cs = (v.get("callsign") or "").strip()
                name = cs if cs else h
                bits = [name]
                if v.get("alt") is not None:
                    bits.append(f'{v["alt"]}ft')
                if v.get("gs") is not None:
                    bits.append(f'{v["gs"]}kt')
                label = " ".join(bits)
                ax.annotate(label, (theta, d_km), textcoords="offset points", xytext=(6, 6), fontsize=8)

        # status footer
        footer = f"In range: {len(pts)} | Tracking: {len(ac)} | {time.strftime('%Y-%m-%d %H:%M:%S')}"
        ax.text(0.02, 0.02, footer, transform=ax.transAxes, ha="left", va="bottom")

        # recent status messages
        if status_msgs:
            ax.text(0.02, 0.06, " / ".join(status_msgs), transform=ax.transAxes, ha="left", va="bottom", fontsize=8)

        plt.pause(0.001)

    # connect TCP
    while True:
        try:
            status_msgs.append("connecting...")
            draw()

            with socket.create_connection((args.host, args.port), timeout=5) as s:
                s.settimeout(1.0)
                status_msgs.append("connected")
                draw()

                buf = b""
                last_draw = time.time()

                while True:
                    try:
                        chunk = s.recv(4096)
                        if not chunk:
                            raise ConnectionError("socket closed")
                        buf += chunk

                        while b"\n" in buf:
                            line, buf = buf.split(b"\n", 1)
                            try:
                                text = line.decode("utf-8", errors="ignore").strip()
                            except Exception:
                                continue
                            if not text:
                                continue

                            msg = parse_sbs_line(text)
                            if not msg:
                                continue

                            h = msg["hex"]
                            state = ac.get(h, {"last_seen": time.time()})
                            state["last_seen"] = time.time()

                            # update fields when present
                            if msg.get("callsign"):
                                state["callsign"] = msg["callsign"]
                            if msg.get("alt") is not None:
                                state["alt"] = msg["alt"]
                            if msg.get("gs") is not None:
                                state["gs"] = msg["gs"]
                            if msg.get("trk") is not None:
                                state["trk"] = msg["trk"]
                            if msg.get("lat") is not None and msg.get("lon") is not None:
                                state["lat"] = msg["lat"]
                                state["lon"] = msg["lon"]

                            ac[h] = state

                        # refresh screen ~2x/sec max
                        if (time.time() - last_draw) > 0.5:
                            draw()
                            last_draw = time.time()

                    except socket.timeout:
                        # still update display periodically even if no data bursts
                        if (time.time() - last_draw) > 0.8:
                            draw()
                            last_draw = time.time()

        except Exception as e:
            status_msgs.append(f"reconnecting ({e})")
            draw()
            time.sleep(2)

if __name__ == "__main__":
    main()
