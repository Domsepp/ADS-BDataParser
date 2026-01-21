#!/usr/bin/env python3
import argparse
import asyncio
import math
import socket
import time
from typing import Dict, Any, Optional, Set

import csv
import io
import os
import base64
from pathlib import Path
from PIL import Image
import requests


from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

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
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(phi1) * 0 + (math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlmb))
    # (above line keeps x correct even if an editor tries to "optimize"; see below)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlmb)
    brng = math.degrees(math.atan2(y, x))
    return (brng + 360) % 360

def safe_float(x: str) -> Optional[float]:
    try:
        return float(x)
    except Exception:
        return None

def safe_int(x: str) -> Optional[int]:
    try:
        return int(x)
    except Exception:
        return None

def parse_sbs_line(line: str) -> Optional[Dict[str, Any]]:
    parts = line.strip().split(",")
    if len(parts) < 22:
        return None
    if parts[0] != "MSG":
        return None

    hexcode = (parts[4] or "").strip().upper()
    if not hexcode:
        return None

    callsign = (parts[10] or "").strip()
    alt = safe_int(parts[11]) if len(parts) > 11 else None
    gs = safe_int(parts[12]) if len(parts) > 12 else None
    trk = safe_int(parts[13]) if len(parts) > 13 else None
    lat = safe_float(parts[14]) if len(parts) > 14 else None
    lon = safe_float(parts[15]) if len(parts) > 15 else None

    return {
        "hex": hexcode,
        "callsign": callsign,
        "alt": alt,
        "gs": gs,
        "trk": trk,
        "lat": lat,
        "lon": lon,
    }

def nice_id(ac: Dict[str, Any]) -> str:
    cs = (ac.get("callsign") or "").strip()
    return cs if cs else ac.get("hex", "??????")

HTML = r"""
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>ADS-B Sonar Radar</title>
  <style>
    :root{
      --bg:#020607;
      --grid: rgba(0, 255, 130, 0.12);
      --grid2: rgba(0, 255, 130, 0.18);
      --dot: rgba(120, 255, 190, 0.95);
      --text: rgba(180, 255, 220, 0.90);
      --muted: rgba(180, 255, 220, 0.65);
      --panel: rgba(0,0,0,0.28);
      --border: rgba(0,255,130,0.12);
      --shadowIn: rgba(0,255,130,0.05);
    }
    html,body{height:100%; margin:0; background:var(--bg); color:var(--text);
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", "Courier New", monospace;
    }

    /* Responsive layout:
       - On wide screens: radar + side panel.
       - On narrow screens: stack, radar stays square and fills width. */
    .wrap{
      height:100%;
      display:grid;
      gap:12px;
      padding:12px;
      box-sizing:border-box;
      grid-template-columns: minmax(280px, 1fr) 360px;
      grid-template-rows: 1fr;
    }
    @media (max-width: 980px){
      .wrap{
        grid-template-columns: 1fr;
        grid-template-rows: auto 1fr;
      }
    }

    .radarBox{
      position:relative;
      width:100%;
      height:100%;
      min-height: 320px;
    }

    /* Keep radar square and scale with viewport */
    canvas{
      width:100%;
      height:100%;
      aspect-ratio: 1 / 1;
      max-height: calc(100vh - 24px);
      border-radius: 14px;
      border: 1px solid var(--border);
      background: radial-gradient(ellipse at center, rgba(0,255,130,0.06) 0%, rgba(0,0,0,0) 55%);
      box-shadow: 0 0 50px var(--shadowIn) inset, 0 0 60px rgba(0,255,130,0.04);
      display:block;
    }

    .panel{
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 14px;
      box-shadow: 0 0 30px var(--shadowIn) inset, 0 0 30px rgba(0,255,130,0.03);
      padding: 12px;
      overflow:auto;
      min-height: 200px;
    }
    .title{font-size:14px; letter-spacing:0.12em; text-transform:uppercase; color:var(--muted);}
    .kv{margin-top:10px; font-size:12px; color:var(--muted); line-height:1.4;}
    .kv b{color:var(--text); font-weight:600;}
    .hint{margin-top:10px; font-size:11px; color:var(--muted); line-height:1.5;}
    .list{margin-top:12px; font-size:12px;}
    .row{padding:8px 10px; border-radius:10px; border:1px solid rgba(0,255,130,0.10);
      margin-bottom:8px; background: rgba(0,0,0,0.18);
    }
    .row .a{display:flex; justify-content:space-between; gap:8px;}
    .row .b{margin-top:4px; color:var(--muted);}
    .pill{
      display:inline-block; padding:2px 8px; border-radius:999px;
      border:1px solid rgba(0,255,130,0.16); color:var(--muted);
      font-size:11px; margin-right:6px;
    }
    .btn{
      cursor:pointer; user-select:none;
      display:inline-block; padding:6px 10px; border-radius:10px;
      border:1px solid rgba(0,255,130,0.16);
      background: rgba(0,0,0,0.22);
      color: var(--text);
      font-size:12px;
      margin-top:10px;
    }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="radarBox">
      <canvas id="c"></canvas>
    </div>

    <div class="panel">
      <div class="title">ADS-B Sonar Radar</div>
      <div class="kv" id="status">Connecting…</div>

      <div class="hint">
        <span class="pill">log scale</span>
        <span class="pill">no sweep</span>
        <span class="pill">responsive</span><br/><br/>
        • Log scale spreads nearby aircraft out<br/>
        • Click “Toggle labels” to declutter
      </div>

      <div class="btn" id="toggle">Toggle labels</div>
      <div class="btn" id="toggle">Toggle labels</div>
    <div class="btn" id="toggleAirports">Airports: OFF</div>
    <div class="btn" id="toggleWeather">Weather: OFF</div>
      <div class="list" id="list"></div>
    </div>
  </div>

<script>
(() => {
  const canvas = document.getElementById("c");
  const ctx = canvas.getContext("2d");
  const statusEl = document.getElementById("status");
  const listEl = document.getElementById("list");
  const toggleBtn = document.getElementById("toggle");

  let showLabels = true;
  toggleBtn.addEventListener("click", ()=> showLabels = !showLabels);

  let W=0,H=0, CX=0,CY=0, R=0;
  
  let showAirports = false;
let showWeather = false;

let airports = [];   // [{ident,name,dist_km,brg_deg,...}]
let weatherImg = null;
let weatherMeta = null;

const toggleAirportsBtn = document.getElementById("toggleAirports");
const toggleWeatherBtn  = document.getElementById("toggleWeather");

toggleAirportsBtn.addEventListener("click", async () => {
  showAirports = !showAirports;
  toggleAirportsBtn.textContent = `Airports: ${showAirports ? "ON" : "OFF"}`;
  if (showAirports && airports.length === 0) await loadAirports();
});

toggleWeatherBtn.addEventListener("click", async () => {
  showWeather = !showWeather;
  toggleWeatherBtn.textContent = `Weather: ${showWeather ? "ON" : "OFF"}`;
  if (showWeather) await loadWeather();
});

async function loadAirports(){
  try{
    const r = await fetch("/airports.json?max_km=250&limit=30");
    const j = await r.json();
    airports = j.airports || [];
  }catch(e){
    console.warn("airports load failed", e);
  }
}

async function loadWeather(){
  try{
    // zoom=7 is a conservative default around Jan 2026 restrictions
    const r = await fetch("/weather.json?zoom=7&size=512");
    const j = await r.json();
    weatherMeta = j;
    const img = new Image();
    img.src = "data:image/png;base64," + j.png_base64;
    await img.decode();
    weatherImg = img;
  }catch(e){
    console.warn("weather load failed", e);
  }
}

// refresh weather occasionally while enabled (every 5 minutes)
setInterval(() => { if (showWeather) loadWeather(); }, 5 * 60 * 1000);


  function resize(){
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    canvas.width = Math.max(1, Math.floor(rect.width * dpr));
    canvas.height = Math.max(1, Math.floor(rect.height * dpr));
    ctx.setTransform(dpr,0,0,dpr,0,0);

    W = rect.width; H = rect.height;
    CX = W/2; CY = H/2;
    R = Math.min(W,H)*0.48;

    // Clear on resize to avoid stretched old frame
    ctx.fillStyle = "rgba(2,6,7,1)";
    ctx.fillRect(0,0,W,H);
  }
  window.addEventListener("resize", resize);
  resize();

  // state pushed from backend
  let planes = [];
  let rangeKm = 120;

  // Log radial mapping: r = R * log(1 + d) / log(1 + range)
  function radialLog(dKm){
    const a = Math.log(1 + Math.max(0, dKm));
    const b = Math.log(1 + Math.max(1e-6, rangeKm));
    return (b > 0) ? (R * (a / b)) : 0;
  }

  function drawGrid(){
    ctx.save();
    ctx.translate(CX, CY);

    // Background wipe each frame (no sweep/persistence)
    ctx.fillStyle = "rgba(2,6,7,1)";
    ctx.fillRect(-CX, -CY, W, H);

    // Circles: still draw 4 rings, but label them with the *distance* that each ring represents on log scale.
    ctx.lineWidth = 1;
    for (let i=1;i<=4;i++){
      ctx.strokeStyle = i===4 ? "rgba(0,255,130,0.18)" : "rgba(0,255,130,0.12)";
      ctx.beginPath();
      ctx.arc(0,0, R*(i/4), 0, Math.PI*2);
      ctx.stroke();
    }

    // Cross lines
    ctx.strokeStyle = "rgba(0,255,130,0.14)";
    ctx.beginPath(); ctx.moveTo(-R,0); ctx.lineTo(R,0); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(0,-R); ctx.lineTo(0,R); ctx.stroke();

    // N label
    ctx.fillStyle = "rgba(180,255,220,0.85)";
    ctx.font = "12px ui-monospace, monospace";
    ctx.textAlign = "center";
    ctx.fillText("N", 0, -R-8);

    // Ring labels: invert the log mapping to show meaningful tick distances
    // d = exp( (r/R) * log(1+range) ) - 1
    ctx.fillStyle = "rgba(180,255,220,0.55)";
    ctx.font = "11px ui-monospace, monospace";
    ctx.textAlign = "left";
    for (let i=1;i<=4;i++){
      const frac = i/4;
      const d = Math.exp(frac * Math.log(1 + rangeKm)) - 1;
      const km = Math.round(d);
      ctx.fillText(km + " km", 6, -R*frac + 12);
    }

    // Center marker
    ctx.fillStyle = "rgba(180,255,220,0.85)";
    ctx.beginPath(); ctx.arc(0,0, 3.5, 0, Math.PI*2); ctx.fill();
    ctx.fillStyle = "rgba(180,255,220,0.70)";
    ctx.font = "11px ui-monospace, monospace";
    ctx.textAlign = "left";
    ctx.fillText("YOU", 8, -6);

    ctx.restore();
  }

  function drawPlanes(){
    ctx.save();
    ctx.translate(CX, CY);

    for (const p of planes){
      const rr = radialLog(p.dist_km);
      const th = (p.brg_deg * Math.PI/180);
      const x = Math.sin(th) * rr;
      const y = -Math.cos(th) * rr;

      // fade older tracks a bit
      const alpha = Math.max(0.20, 1.0 - (p.age_s / 30.0));

      ctx.fillStyle = `rgba(120,255,190,${0.95*alpha})`;
      ctx.shadowColor = `rgba(0,255,130,${0.25*alpha})`;
      ctx.shadowBlur = 10;

      ctx.beginPath();
      ctx.arc(x,y, 3.0, 0, Math.PI*2);
      ctx.fill();
      ctx.shadowBlur = 0;
      
      if (p.trk != null && isFinite(p.trk)) {
  const th2 = (p.trk * Math.PI/180);

  // arrow length in pixels (optionally scale with speed)
  const base = 10;
  const extra = (p.gs != null && isFinite(p.gs)) ? Math.min(18, Math.max(0, p.gs / 25)) : 0;
  const L = base + extra;

  const dx = Math.sin(th2) * L;
  const dy = -Math.cos(th2) * L;

  // line
  ctx.strokeStyle = `rgba(180,255,220,${0.55*alpha})`;
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.moveTo(x, y);
  ctx.lineTo(x + dx, y + dy);
  ctx.stroke();

  // arrow head
  const head = 5;
  const ang = Math.atan2(dy, dx);
  ctx.beginPath();
  ctx.moveTo(x + dx, y + dy);
  ctx.lineTo(x + dx - head * Math.cos(ang - 0.55), y + dy - head * Math.sin(ang - 0.55));
  ctx.lineTo(x + dx - head * Math.cos(ang + 0.55), y + dy - head * Math.sin(ang + 0.55));
  ctx.closePath();
  ctx.fillStyle = `rgba(180,255,220,${0.55*alpha})`;
  ctx.fill();
}

      if (showLabels){
        ctx.fillStyle = `rgba(180,255,220,${0.85*alpha})`;
        ctx.font = "11px ui-monospace, monospace";
        ctx.textAlign = "left";
        const alt = (p.alt != null) ? (p.alt + "ft") : "";
        const gs  = (p.gs  != null) ? (p.gs  + "kt") : "";
        const txt = [p.id, alt, gs].filter(Boolean).join(" ");
        ctx.fillText(txt, x+8, y-8);
      }
    }

    ctx.restore();
  }
  
  function drawWeatherOverlay(){
  if (!showWeather || !weatherImg) return;

  // Draw centered square image, clipped to radar circle.
  // NOTE: Your aircraft are log-scaled; this overlay is “ND-style” visual and won’t be metrically perfect under log scaling.
  ctx.save();
  ctx.beginPath();
  ctx.arc(CX, CY, R, 0, Math.PI*2);
  ctx.clip();

  const x0 = CX - R;
  const y0 = CY - R;
  const w = 2 * R;
  const h = 2 * R;

  ctx.globalAlpha = 0.55;
  ctx.drawImage(weatherImg, x0, y0, w, h);
  ctx.globalAlpha = 1.0;

  ctx.restore();
}

function drawAirportsOverlay(){
  if (!showAirports || !airports || airports.length === 0) return;

  ctx.save();
  ctx.translate(CX, CY);

  for (const ap of airports){
    const rr = radialLog(ap.dist_km);            // use same radial mapping as planes
    const th = (ap.brg_deg * Math.PI/180);
    const x = Math.sin(th) * rr;
    const y = -Math.cos(th) * rr;

    // small “airport” triangle marker
    ctx.fillStyle = "rgba(180,255,220,0.70)";
    ctx.beginPath();
    ctx.moveTo(x, y-5);
    ctx.lineTo(x-4, y+4);
    ctx.lineTo(x+4, y+4);
    ctx.closePath();
    ctx.fill();

    // label a few closest to reduce clutter
    // (airports already sorted by distance from backend)
  }

  // label only the closest 8
  ctx.fillStyle = "rgba(180,255,220,0.75)";
  ctx.font = "11px ui-monospace, monospace";
  ctx.textAlign = "left";

  for (const ap of airports.slice(0, 8)){
    const rr = radialLog(ap.dist_km);
    const th = (ap.brg_deg * Math.PI/180);
    const x = Math.sin(th) * rr;
    const y = -Math.cos(th) * rr;
    const tag = ap.iata || ap.icao || ap.ident;
    ctx.fillText(tag, x+8, y-8);
  }

  ctx.restore();
}


  function renderList(){
    const copy = [...planes].sort((a,b)=>a.dist_km-b.dist_km).slice(0,12);
    listEl.innerHTML = copy.map(p => {
      const alt = (p.alt!=null) ? `${p.alt}ft` : "—";
      const gs  = (p.gs !=null) ? `${p.gs}kt` : "—";
      return `
        <div class="row">
          <div class="a">
            <div><b>${p.id}</b></div>
            <div>${p.dist_km.toFixed(1)} km @ ${Math.round(p.brg_deg)}°</div>
          </div>
          <div class="b">ALT ${alt} • GS ${gs} • age ${Math.round(p.age_s)}s</div>
        </div>
      `;
    }).join("");
  }

  // simple render loop (no sweep)
  function loop(){
      drawGrid();
  drawWeatherOverlay();   // behind aircraft
  drawAirportsOverlay();  // on top of weather, behind aircraft labels
  drawPlanes();
  requestAnimationFrame(loop);
  }

  // websocket
  const proto = (location.protocol === "https:") ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws`);

  ws.onopen = () => { statusEl.innerHTML = `<b>Status:</b> connected`; };
  ws.onclose = () => { statusEl.innerHTML = `<b>Status:</b> disconnected`; };
  ws.onerror = () => { statusEl.innerHTML = `<b>Status:</b> error`; };

  ws.onmessage = (ev) => {
    const pkt = JSON.parse(ev.data);
    rangeKm = pkt.range_km;

    planes = pkt.aircraft.map(a => ({
      id: a.id,
      dist_km: a.dist_km,
      brg_deg: a.brg_deg,
      alt: a.alt,
      gs: a.gs,
      trk: a.trk,
      age_s: a.age_s
    }));

    statusEl.innerHTML =
      `<b>Status:</b> connected<br/>
       <b>Source:</b> ${pkt.source}<br/>
       <b>In range:</b> ${planes.length} • <b>Tracking:</b> ${pkt.tracking}<br/>
       <b>Updated:</b> ${new Date(pkt.ts*1000).toLocaleTimeString()}`;

    renderList();
  };

  loop();
})();
</script>
</body>
</html>
"""

OURAIRPORTS_CSV_URL = "https://davidmegginson.github.io/ourairports-data/airports.csv"
AIRPORTS_CACHE_FILE = Path("airports.csv")

RAINVIEWER_MAPS_URL = "https://api.rainviewer.com/public/weather-maps.json"

def ensure_airports_csv():
    if AIRPORTS_CACHE_FILE.exists() and AIRPORTS_CACHE_FILE.stat().st_size > 1_000_000:
        return
    r = requests.get(OURAIRPORTS_CSV_URL, timeout=20)
    r.raise_for_status()
    AIRPORTS_CACHE_FILE.write_bytes(r.content)

def load_nearest_airports(user_lat, user_lon, max_km=200.0, limit=25):
    ensure_airports_csv()

    out = []
    with AIRPORTS_CACHE_FILE.open("r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                lat = float(row["latitude_deg"])
                lon = float(row["longitude_deg"])
            except Exception:
                continue

            # skip closed / weird entries
            atype = (row.get("type") or "")
            if atype in ("closed",):
                continue

            d = haversine_km(user_lat, user_lon, lat, lon)
            if d > max_km:
                continue

            brg = bearing_deg(user_lat, user_lon, lat, lon)
            ident = (row.get("ident") or "").strip()
            name = (row.get("name") or "").strip()
            iata = (row.get("iata_code") or "").strip()
            icao = (row.get("icao_code") or "").strip()

            out.append({
                "ident": ident or icao or iata or "????",
                "name": name,
                "iata": iata,
                "icao": icao,
                "type": atype,
                "lat": lat,
                "lon": lon,
                "dist_km": d,
                "brg_deg": brg,
            })

    out.sort(key=lambda x: x["dist_km"])
    return out[:limit]

def rainviewer_latest_radar_frame():
    # Weather Maps API: host + radar.past/nowcast frames :contentReference[oaicite:2]{index=2}
    j = requests.get(RAINVIEWER_MAPS_URL, timeout=10).json()
    host = j["host"]
    radar = j.get("radar", {})
    # Prefer most recent "past" frame (more reliable around Jan 2026 per API changes)
    frames = radar.get("past", []) or radar.get("nowcast", [])
    if not frames:
        raise RuntimeError("No radar frames available from RainViewer")
    frame = frames[-1]
    return host, frame["path"], int(frame["time"])

def fetch_rainviewer_widget_png(lat, lon, zoom, size=512, color=2, smooth=1, snow=0):
    host, path, ts = rainviewer_latest_radar_frame()
    # URL format (lat/lon centered widget): {path}/{size}/{z}/{lat}/{lon}/{color}/{options}.png :contentReference[oaicite:3]{index=3}
    url = f"{host}{path}/{size}/{zoom}/{lat:.5f}/{lon:.5f}/{color}/{smooth}_{snow}.png"
    r = requests.get(url, timeout=15)
    r.raise_for_status()
    return ts, r.content

def composite_weather_for_radar(lat, lon, zoom, size=512):
    # Convert RainViewer PNG into "green-ish" monochrome for sonar vibe.
    # NOTE: We’re not decoding dBZ; this is a visual overlay like many EFB/ND widgets.
    ts, png_bytes = fetch_rainviewer_widget_png(lat, lon, zoom=zoom, size=size, color=2, smooth=1, snow=0)
    im = Image.open(io.BytesIO(png_bytes)).convert("RGBA")

    # Optional: make it more “aircraft display” by boosting alpha + tinting to green
    px = im.load()
    w, h = im.size
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            # keep intensity but bias toward green
            intensity = max(r, g, b)
            px[x, y] = (0, min(255, int(intensity*1.1)), 0, min(200, int(a*1.0)))

    out = io.BytesIO()
    im.save(out, format="PNG")
    return ts, out.getvalue()


def make_app(args):
    app = FastAPI()
    clients: Set[WebSocket] = set()
    ac_state: Dict[str, Dict[str, Any]] = {}

    def prune(now: float):
        stale = [h for h,v in ac_state.items() if now - v["last_seen"] > args.stale_sec]
        for h in stale:
            del ac_state[h]

    def snapshot(now: float):
        prune(now)
        aircraft = []
        for h, v in ac_state.items():
            lat = v.get("lat"); lon = v.get("lon")
            if lat is None or lon is None:
                continue
            d_km = haversine_km(args.lat, args.lon, lat, lon)
            if d_km > args.range_km:
                continue
            brg = bearing_deg(args.lat, args.lon, lat, lon)
            aircraft.append({
                "id": nice_id(v),
                "hex": h,
                "dist_km": d_km,
                "brg_deg": brg,
                "alt": v.get("alt"),
                "gs": v.get("gs"),
                "trk": v.get("trk"),
                "age_s": max(0.0, now - v["last_seen"]),
            })
        aircraft.sort(key=lambda x: x["dist_km"])
        return {
            "ts": now,
            "source": f"{args.sbs_host}:{args.sbs_port}",
            "range_km": args.range_km,
            "tracking": len(ac_state),
            "aircraft": aircraft,
        }

    async def broadcast_loop():
        while True:
            await asyncio.sleep(args.broadcast_interval)
            payload = snapshot(time.time())
            dead = []
            for ws in list(clients):
                try:
                    await ws.send_json(payload)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                clients.discard(ws)

    async def sbs_reader_loop():
        while True:
            try:
                await asyncio.to_thread(_blocking_sbs_reader, args, ac_state)
            except Exception:
                await asyncio.sleep(2)

    @app.on_event("startup")
    async def startup():
        asyncio.create_task(broadcast_loop())
        asyncio.create_task(sbs_reader_loop())

    @app.get("/", response_class=HTMLResponse)
    async def index():
        return HTML

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        await ws.accept()
        clients.add(ws)
        try:
            await ws.send_json(snapshot(time.time()))
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            clients.discard(ws)


    @app.get("/airports.json")
    async def airports_json(max_km: float = 200.0, limit: int = 25):
        return {
            "ts": time.time(),
            "airports": load_nearest_airports(args.lat, args.lon, max_km=max_km, limit=limit),
        }

    @app.get("/weather.json")
    async def weather_json(zoom: int = 7, size: int = 512):
        # RainViewer free tiles are limited (zoom restrictions changed in 2025; and further restrictions start Jan 1, 2026) :contentReference[oaicite:4]{index=4}
        zoom = max(0, min(int(zoom), 7))  # safe default for Jan 2026
        ts, png = composite_weather_for_radar(args.lat, args.lon, zoom=zoom, size=int(size))
        b64 = base64.b64encode(png).decode("ascii")
        return {
            "ts": time.time(),
            "radar_frame_ts": ts,
            "zoom": zoom,
            "size": int(size),
            "png_base64": b64,
            "source": "RainViewer",
        }


    return app

def _blocking_sbs_reader(args, ac_state):
    with socket.create_connection((args.sbs_host, args.sbs_port), timeout=8) as s:
        s.settimeout(2.0)
        buf = b""
        while True:
            chunk = s.recv(4096)
            if not chunk:
                raise ConnectionError("SBS socket closed")
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                text = line.decode("utf-8", errors="ignore").strip()
                if not text:
                    continue
                msg = parse_sbs_line(text)
                if not msg:
                    continue

                h = msg["hex"]
                st = ac_state.get(h, {})
                st["hex"] = h
                st["last_seen"] = time.time()

                if msg.get("callsign"):
                    st["callsign"] = msg["callsign"]
                if msg.get("alt") is not None:
                    st["alt"] = msg["alt"]
                if msg.get("gs") is not None:
                    st["gs"] = msg["gs"]
                if msg.get("trk") is not None:
                    st["trk"] = msg["trk"]
                if msg.get("lat") is not None and msg.get("lon") is not None:
                    st["lat"] = msg["lat"]
                    st["lon"] = msg["lon"]

                ac_state[h] = st

def main():
    p = argparse.ArgumentParser(description="Serve a responsive, dark radar web UI from SBS TCP (port 30003).")
    p.add_argument("--sbs-host", default="192.168.1.109", help="Pi SBS host (default: 192.168.1.109)")
    p.add_argument("--sbs-port", type=int, default=30003, help="Pi SBS port (default: 30003)")
    p.add_argument("--lat", type=float, required=True, help="Your latitude")
    p.add_argument("--lon", type=float, required=True, help="Your longitude")
    p.add_argument("--range-km", type=float, default=120.0, help="Radar range km (default: 120)")
    p.add_argument("--stale-sec", type=float, default=30.0, help="Drop aircraft if no update for N sec (default: 30)")
    p.add_argument("--broadcast-interval", type=float, default=0.5, help="WebSocket push interval (default: 0.5s)")
    p.add_argument("--listen", default="0.0.0.0", help="Web listen address (default: 0.0.0.0)")
    p.add_argument("--port", type=int, default=8000, help="Web listen port (default: 8000)")
    args = p.parse_args()

    app = make_app(args)

    import uvicorn
    uvicorn.run(app, host=args.listen, port=args.port, log_level="warning")

if __name__ == "__main__":
    main()
