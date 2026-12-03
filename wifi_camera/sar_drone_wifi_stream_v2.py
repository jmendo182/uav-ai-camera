#!/usr/bin/env python3
"""SAR Drone Wi-Fi AI Camera V2: Raspberry Pi 5 browser dashboard.

Based on the verified Pi Wi-Fi Camera V1.1.  Separate file; does not modify V1.1.
- Camera Module 3 (Picamera2) + existing trained YOLO11n model on Pi.
- Browser MJPEG view; adjustable fire/strong-smoke thresholds and tentative visibility.
- Spatial 3-of-5 temporal candidate filter; separate session CSV and screenshots.
- Automatic private WLAN IPv4 and optional ULA IPv6 listeners.
- Browser Basic authentication using a fresh random password each startup.

SECURITY: HTTP/BASIC is NOT encrypted.  On trusted LAN only. Never expose to WAN,
port-forward, or use on a hostile/shared public Wi-Fi network.  Add HTTPS and proper
access controls before deploying remotely or on untrusted networks.
"""

import argparse
import base64
import binascii
import csv
import hmac
import ipaddress
import json
import secrets
import socket
import subprocess
import threading
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import perf_counter, sleep
from urllib.parse import urlsplit

import cv2
import numpy as np

BASE = Path.home() / "sar_drone_ai"
MODEL_PATH = BASE / "models" / "best.pt"
CAPTURE_SIZE = (640, 360)
DISPLAY_SIZE = (960, 540)
HEADER_HEIGHT = 70
FOOTER_HEIGHT = 92
SAMPLE_INTERVAL = 0.20
IOU_THRESHOLD = 0.30
WINDOW_SIZE = 5
REQUIRED_MATCHES = 3
TENTATIVE_CONF = 0.10

# OpenCV drawing uses BGR colors, consistent with the original V1.1 code.
RED = (50, 55, 235)
BLUE = (245, 160, 40)
YELLOW = (0, 210, 255)
WHITE = (245, 245, 245)
GRAY = (180, 185, 193)
BACKGROUND = (24, 26, 33)

PAGE = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SAR Drone | Wi-Fi AI Camera V2</title>
<style>
:root{color-scheme:dark;font-family:system-ui,-apple-system,Segoe UI,Arial,sans-serif}
*{box-sizing:border-box}body{margin:0;background:#10151b;color:#eef3f8}
main{max-width:1160px;margin:0 auto;padding:20px 16px 32px}
h1{font-size:1.45rem;margin:0 0 5px}p{margin:7px 0 16px;color:#becbd8;line-height:1.5;font-size:.91rem}
.layout{display:grid;grid-template-columns:minmax(0,2fr) minmax(260px,1fr);gap:16px}
.panel{border:1px solid #394754;border-radius:12px;padding:16px;background:#19212a}
.video{display:block;width:100%;height:auto;background:#0d1115;border-radius:7px;border:1px solid #475361}
h2{font-size:1.07rem;margin:0 0 12px}.sub{font-size:.82rem;color:#abbac8}
button{background:#335b84;border:1px solid #6792b6;color:white;cursor:pointer;border-radius:7px;
 padding:10px 12px;font-size:.9rem;font-weight:600}button:hover{background:#4475a2}
button:focus-visible,input:focus-visible,a:focus-visible{outline:2px solid #91d1ff;outline-offset:2px}
button:disabled{opacity:.48;cursor:not-allowed}
.buttons{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0 16px}
label.slider{display:block;margin:15px 0}.sliderline{display:flex;justify-content:space-between;margin-bottom:7px}
input[type=range]{width:100%;accent-color:#85bbeb}input[type=checkbox]{accent-color:#85bbeb;width:17px;height:17px}
.check{display:flex;align-items:center;gap:9px;margin:15px 0}
.info{font-size:.81rem;color:#c1cbd4;line-height:1.45}
.status{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:9px;margin:14px 0}
.metric{background:#101820;border:1px solid #344555;padding:10px;border-radius:9px;min-width:0}
.metric small{display:block;color:#a7b9c9;font-size:.72rem;margin-bottom:6px}
.metric strong{font-size:1.12rem;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.good{color:#7ed6ad}.warn{color:#ffc67c}.bad{color:#ff8b8b}
#notice{min-height:38px;color:#b7d5ec;margin:10px 0 0;font-size:.85rem;overflow-wrap:anywhere}
a{color:#abd9ff}footer{margin-top:15px;color:#a6b5c4;font-size:.81rem;line-height:1.5}
@media(max-width:800px){.layout{grid-template-columns:1fr}}
</style></head><body><main>
<h1>SAR DRONE / LIVE AI CAMERA V2</h1>
<p>Camera Module 3 + YOLO11n inference runs on Raspberry Pi 5. Red = fire,
 blue = stronger smoke, yellow = tentative smoke. All detection candidates are
 experimental and are <strong>not verified emergency alerts</strong>.</p>
<div class="layout">
<section class="panel" aria-label="Live video">
<h2>Live annotated video</h2>
<img class="video" src="/stream.mjpg" alt="Live annotated Raspberry Pi AI camera video">
<div class="status" aria-live="polite">
<div class="metric"><small>Processing speed</small><strong id="fps">-- FPS</strong></div>
<div class="metric"><small>Frames analyzed</small><strong id="frames">--</strong></div>
<div class="metric"><small>Persistent fire candidate</small><strong id="fireStatus">--</strong></div>
<div class="metric"><small>Persistent smoke candidate</small><strong id="smokeStatus">--</strong></div>
<div class="metric"><small>Raw fire frames</small><strong id="rawFire">--</strong></div>
<div class="metric"><small>Strong / tentative smoke frames</small><strong id="rawSmoke">--</strong></div>
</div>
<div class="sub" id="connection">Connecting to Raspberry Pi...</div>
</section>
<section class="panel" aria-label="Detection controls">
<h2>Detection controls</h2>
<div class="sub">Confidence presets</div>
<div class="buttons"><button id="sensitive">0.25 · Sensitive</button>
<button id="strict">0.50 · Strict</button></div>
<label class="slider" for="fireRange">
<span class="sliderline"><span>Fire threshold</span><strong id="fireValue">0.25</strong></span>
<input id="fireRange" type="range" min="0.10" max="0.90" step="0.05" value="0.25"></label>
<label class="slider" for="smokeRange">
<span class="sliderline"><span>Strong smoke threshold</span><strong id="smokeValue">0.25</strong></span>
<input id="smokeRange" type="range" min="0.15" max="0.90" step="0.05" value="0.25"></label>
<label class="check" for="tentative">
<input id="tentative" type="checkbox" checked>
Show tentative smoke boxes (confidence at least 0.10)</label>
<p class="info">Changing a threshold resets the 3-of-5 temporal history.
Detection counts continue accumulating for this session.</p>
<button id="save">Save annotated screenshot on Pi</button>
<p id="notice" role="status"></p>
<p class="info"><span id="lastScreenshot">No screenshot saved yet.</span>
 <a id="viewScreenshot" href="/saved-screenshot.jpg" target="_blank" rel="noopener" hidden>View saved screenshot</a></p>
<p class="info">Only use this HTTP viewer on a trusted local network. Your
browser login protects against casual access, but HTTP does not encrypt passwords or video.</p>
</section></div>
<footer>To stop camera processing and save the session summary, press Ctrl+C
once on the Raspberry Pi terminal. The video will stop when the Pi application stops.</footer>
</main><script>
'use strict';
const $ = id => document.getElementById(id);
let lastSettingRevision = -1;
let busy = false;
let editing = false;
let noticeTimer = 0;
function notice(message){$('notice').textContent = message;}
async function request(path, options={}){
 const result = await fetch(path,{cache:'no-store',...options});
 if(!result.ok){let detail='';try{const j=await result.json(); detail=j.error||'';}catch(_e){}
 throw new Error(detail || ('HTTP '+result.status));}
 return result.json();
}
function updateSliders(fire,smoke){
 $('fireRange').value=fire;$('smokeRange').value=smoke;
 $('fireValue').textContent=Number(fire).toFixed(2);
 $('smokeValue').textContent=Number(smoke).toFixed(2);
}
async function changeSettings(data){
 if(busy)return;
 busy=true;notice('Applying settings on Raspberry Pi...');
 try{const out=await request('/api/settings',{
   method:'POST',headers:{'Content-Type':'application/json','X-SAR-UI':'1'},
   body:JSON.stringify(data)});
   notice('Settings requested. Waiting for next processed frame.');
   if(out.settings) updateSliders(out.settings.fire_conf,out.settings.smoke_conf);
 }catch(err){notice('Setting failed: '+err.message);}
 finally{busy=false;editing=false;}
}
$('sensitive').onclick=()=>changeSettings({fire_conf:0.25,smoke_conf:0.25});
$('strict').onclick=()=>changeSettings({fire_conf:0.50,smoke_conf:0.50});
for(const [id,label] of [['fireRange','fireValue'],['smokeRange','smokeValue']]){
 $(id).addEventListener('input',()=>{$(label).textContent=Number($(id).value).toFixed(2);editing=true;});
 $(id).addEventListener('change',()=>changeSettings({
   fire_conf:Number($('fireRange').value),smoke_conf:Number($('smokeRange').value)}));
}
$('tentative').addEventListener('change',()=>changeSettings({show_tentative:$('tentative').checked}));
$('save').onclick=async()=>{
 $('save').disabled=true;notice('Requesting screenshot...');
 try{await request('/api/screenshot',{method:'POST',headers:{'Content-Type':'application/json','X-SAR-UI':'1'},body:'{}'});
 notice('Screenshot queued; waiting for a processed frame.');}
 catch(err){notice('Screenshot failed: '+err.message);}
 finally{$('save').disabled=false;}
};
async function poll(){
 try{const s=await request('/api/status');
 $('connection').textContent=s.running?'Connected · Pi is processing frames':'Camera is starting / not running';
 $('fps').textContent=Number(s.fps||0).toFixed(1)+' FPS';
 $('frames').textContent=Number(s.frames).toLocaleString();
 $('fireStatus').textContent=s.persistent_fire?'ACTIVE (unverified)':'None';
 $('fireStatus').className=s.persistent_fire?'bad':'good';
 $('smokeStatus').textContent=s.persistent_smoke?'ACTIVE (unverified)':'None';
 $('smokeStatus').className=s.persistent_smoke?'warn':'good';
 $('rawFire').textContent=Number(s.raw_fire).toLocaleString();
 $('rawSmoke').textContent=Number(s.strong_smoke).toLocaleString()+' / '+Number(s.tentative_smoke).toLocaleString();
 if(!editing && !busy && (s.settings_revision!==lastSettingRevision)){
   updateSliders(s.settings.fire_conf,s.settings.smoke_conf);
   $('tentative').checked=s.settings.show_tentative;
   lastSettingRevision=s.settings_revision;
 }
 if(s.last_screenshot){
   $('lastScreenshot').textContent='Saved on Pi: '+s.last_screenshot;
   $('viewScreenshot').hidden=false;
   $('viewScreenshot').href='/saved-screenshot.jpg?v='+encodeURIComponent(s.last_screenshot);
 }
 if(s.screenshot_pending)notice('Screenshot queued; waiting for frame...');
 if(s.last_error)notice(s.last_error);
 }catch(err){$('connection').textContent='Unable to reach Raspberry Pi: '+err.message;}
}
poll();setInterval(poll,1100);
</script></body></html>'''.encode('utf-8')


def overlap_iou(a, b):
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    intersection = max(0, x2 - x1) * max(0, y2 - y1)
    area_a = max(0, a[2] - a[0]) * max(0, a[3] - a[1])
    area_b = max(0, b[2] - b[0]) * max(0, b[3] - b[1])
    union = area_a + area_b - intersection
    return intersection / union if union > 0 else 0.0


def has_persistent_location(history, category):
    if len(history) < REQUIRED_MATCHES:
        return False
    anchors = [box for sample in history for box in sample[category]]
    for anchor in anchors:
        matches = sum(any(overlap_iou(anchor, box) >= IOU_THRESHOLD
                          for box in sample[category]) for sample in history)
        if matches >= REQUIRED_MATCHES:
            return True
    return False


def draw_text(image, text, point, color=WHITE, scale=0.52, thickness=1):
    cv2.putText(image, text, point, cv2.FONT_HERSHEY_SIMPLEX,
                scale, color, thickness, cv2.LINE_AA)


class SharedFrame:
    def __init__(self):
        self.condition = threading.Condition()
        self.image = None
        self.sequence = 0
        self.closed = False

    def publish(self, jpg):
        with self.condition:
            self.image = jpg
            self.sequence += 1
            self.condition.notify_all()

    def next_frame(self, previous):
        with self.condition:
            self.condition.wait_for(
                lambda: self.closed or (self.image is not None and self.sequence != previous), timeout=3.0
            )
            if self.closed:
                return None, previous
            return self.image, self.sequence

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()


class DashboardState:
    """Lock shared data; inference and camera operations remain on the main thread."""
    def __init__(self, fire_conf=0.25, smoke_conf=0.25):
        self.lock = threading.Lock()
        self.settings = {"fire_conf": fire_conf, "smoke_conf": smoke_conf,
                         "show_tentative": True}
        self.revision = 0
        self.stats = {
            "running": False, "fps": 0.0, "frames": 0, "samples": 0,
            "raw_fire": 0, "strong_smoke": 0, "tentative_smoke": 0,
            "persistent_fire": False, "persistent_smoke": False,
            "persistent_fire_starts": 0, "persistent_smoke_starts": 0,
            "last_error": None,
        }
        self.screenshot_pending = False
        self.screenshot_busy = False
        self.last_screenshot = None
        self.last_screenshot_path = None

    def snapshot_settings(self):
        with self.lock:
            return dict(self.settings), self.revision

    def update_settings(self, changes):
        with self.lock:
            new = dict(self.settings)
            new.update(changes)
            if new != self.settings:
                self.settings = new
                self.revision += 1
            return dict(self.settings), self.revision

    def update_stats(self, **data):
        with self.lock:
            self.stats.update(data)

    def snapshot_status(self):
        with self.lock:
            return {**self.stats, "settings": dict(self.settings),
                    "settings_revision": self.revision,
                    "screenshot_pending": self.screenshot_pending or self.screenshot_busy,
                    "last_screenshot": self.last_screenshot}

    def queue_screenshot(self):
        with self.lock:
            if self.screenshot_pending or self.screenshot_busy:
                return False
            self.screenshot_pending = True
            return True

    def take_screenshot_request(self):
        with self.lock:
            if not self.screenshot_pending:
                return False
            self.screenshot_pending = False
            self.screenshot_busy = True
            return True

    def complete_screenshot(self, path=None, error=None):
        with self.lock:
            self.screenshot_busy = False
            if path is not None:
                self.last_screenshot = path.name
                self.last_screenshot_path = path
            if error:
                self.stats["last_error"] = error

    def saved_image(self):
        with self.lock:
            return self.last_screenshot_path


class IPv4ThreadingServer(ThreadingHTTPServer):
    address_family = socket.AF_INET
    daemon_threads = True
    allow_reuse_address = True


class IPv6ThreadingServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6
    daemon_threads = True
    allow_reuse_address = True


def private_interface_addresses(interface):
    """Same private-interface selection as working V1.1; never bind 0.0.0.0/:: ."""
    try:
        output = subprocess.check_output(
            ["ip", "-j", "addr", "show", "dev", interface],
            text=True, stderr=subprocess.PIPE
        )
        records = json.loads(output)
    except (subprocess.CalledProcessError, FileNotFoundError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not read network interface {interface!r}: {exc}") from exc
    if not records:
        raise RuntimeError(f"Network interface {interface!r} was not found")

    ipv4, ipv6 = None, None
    lan_blocks = (
        ipaddress.IPv4Network("10.0.0.0/8"),
        ipaddress.IPv4Network("172.16.0.0/12"),
        ipaddress.IPv4Network("192.168.0.0/16"),
    )
    ula_block = ipaddress.IPv6Network("fc00::/7")
    for entry in records[0].get("addr_info", []):
        address = entry.get("local", "")
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError:
            continue
        if isinstance(parsed, ipaddress.IPv4Address) and any(
            parsed in block for block in lan_blocks
        ):
            ipv4 = ipv4 or address
        elif isinstance(parsed, ipaddress.IPv6Address) and parsed in ula_block:
            ipv6 = ipv6 or address
    if ipv4 is None:
        raise RuntimeError(
            f"No private IPv4 on {interface!r}. Connect Pi/Windows to a trusted LAN "
            "or select a different interface using --interface."
        )
    return ipv4, ipv6


def parse_settings(body):
    """Parse/validate API settings, refusing unexpected fields and unsafe values."""
    if not isinstance(body, dict) or not body:
        raise ValueError("Expected a nonempty JSON settings object")
    allowed = {"fire_conf", "smoke_conf", "show_tentative"}
    if not body.keys() <= allowed:
        raise ValueError("Unknown setting name")
    changes = {}
    for key in ("fire_conf", "smoke_conf"):
        if key in body:
            value = body[key]
            if isinstance(value, bool) or not isinstance(value, (float, int)):
                raise ValueError(f"{key} must be a number")
            number = float(value)
            minimum = 0.10 if key == "fire_conf" else 0.15
            if not minimum <= number <= 0.95:
                raise ValueError(f"{key} must be between {minimum:.2f} and 0.95")
            changes[key] = round(number, 3)
    if "show_tentative" in body:
        if not isinstance(body["show_tentative"], bool):
            raise ValueError("show_tentative must be true or false")
        changes["show_tentative"] = body["show_tentative"]
    return changes


def make_handler(shared, state, password):
    class CameraHandler(BaseHTTPRequestHandler):
        server_version = "SARCameraV2"

        def log_message(self, format_, *args):
            if urlsplit(self.path).path not in ("/stream.mjpg", "/api/status"):
                super().log_message(format_, *args)

        def authenticated(self):
            auth = self.headers.get("Authorization", "")
            if not auth.startswith("Basic "):
                return False
            try:
                decoded = base64.b64decode(auth[6:], validate=True).decode("utf-8")
                username, supplied = decoded.split(":", 1)
            except (ValueError, UnicodeDecodeError, binascii.Error):
                return False
            return hmac.compare_digest(username, "sar") and hmac.compare_digest(supplied, password)

        def require_auth(self):
            if self.authenticated():
                return True
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="SAR Drone Pi Camera V2"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False

        def send_json(self, code, data):
            payload = json.dumps(data).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            if not self.require_auth():
                return
            path = urlsplit(self.path).path
            if path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(PAGE)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(PAGE)
            elif path == "/favicon.ico":
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif path == "/api/status":
                self.send_json(200, state.snapshot_status())
            elif path == "/saved-screenshot.jpg":
                screenshot = state.saved_image()
                if screenshot is None or not screenshot.is_file():
                    self.send_json(404, {"error": "No saved screenshot yet"})
                    return
                try:
                    image_bytes = screenshot.read_bytes()
                except OSError:
                    self.send_json(500, {"error": "Unable to read saved screenshot"})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(image_bytes)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(image_bytes)
            elif path == "/stream.mjpg":
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
                self.send_header("Pragma", "no-cache")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                previous = -1
                try:
                    while not shared.closed:
                        jpg, sequence = shared.next_frame(previous)
                        if jpg is None:
                            if shared.closed:
                                break
                            continue
                        if sequence == previous:
                            continue
                        previous = sequence
                        self.wfile.write(b"--frame\r\n")
                        self.wfile.write(b"Content-Type: image/jpeg\r\n")
                        self.wfile.write(f"Content-Length: {len(jpg)}\r\n\r\n".encode("ascii"))
                        self.wfile.write(jpg)
                        self.wfile.write(b"\r\n")
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
            else:
                self.send_json(404, {"error": "Not found"})

        def do_POST(self):
            if not self.require_auth():
                return
            path = urlsplit(self.path).path
            if path not in ("/api/settings", "/api/screenshot"):
                self.send_json(404, {"error": "Not found"})
                return
            # Custom header + JSON make cross-origin forms incapable of changing settings;
            # cross-origin fetch with this header requires CORS preflight, which we don't allow.
            if (self.headers.get("X-SAR-UI") != "1"
                    or self.headers.get("Content-Type", "").split(";")[0].strip().lower()
                    != "application/json"):
                self.send_json(403, {"error": "Requests must come from this dashboard"})
                return
            origin = self.headers.get("Origin")
            host = self.headers.get("Host", "")
            if origin and origin != "http://" + host:
                self.send_json(403, {"error": "Cross-origin controls are not allowed"})
                return
            try:
                size = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                size = -1
            if not 0 <= size <= 2048:
                self.send_json(413, {"error": "Invalid JSON body length"})
                return
            try:
                data = json.loads(self.rfile.read(size))
            except (json.JSONDecodeError, UnicodeDecodeError):
                self.send_json(400, {"error": "Invalid JSON"})
                return
            if path == "/api/settings":
                try:
                    changes = parse_settings(data)
                except ValueError as exc:
                    self.send_json(400, {"error": str(exc)})
                    return
                settings, revision = state.update_settings(changes)
                self.send_json(200, {"ok": True, "settings": settings,
                                     "settings_revision": revision})
            else:
                if data != {}:
                    self.send_json(400, {"error": "Screenshot requires an empty JSON object"})
                    return
                if not state.queue_screenshot():
                    self.send_json(409, {"error": "A screenshot is already pending"})
                    return
                self.send_json(202, {"ok": True, "message": "Screenshot queued on Pi"})

    return CameraHandler


def main():
    parser = argparse.ArgumentParser(
        description="Raspberry Pi 5 YOLO camera with authenticated local browser controls")
    parser.add_argument("--interface", default="wlan0", help="Local Wi-Fi interface")
    parser.add_argument("--network-check", action="store_true", help="Show addresses only")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--fire-confidence", type=float, default=0.25)
    parser.add_argument("--smoke-alert-confidence", type=float, default=0.25)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Port must be 1024-65535")
    if not (0.10 <= args.fire_confidence <= 0.95
            and 0.15 <= args.smoke_alert_confidence <= 0.95):
        parser.error("Fire threshold must be 0.10-0.95, stronger smoke 0.15-0.95")

    lan_ipv4, lan_ipv6 = private_interface_addresses(args.interface)
    hostname = socket.gethostname().strip() or "raspberrypi"
    print("SAR DRONE - WIFI CAMERA V2 NETWORK")
    print("Interface:", args.interface)
    print("Private IPv4:", lan_ipv4)
    print("Private IPv6 ULA:", lan_ipv6 or "not available")
    print("TRY FROM WINDOWS:")
    print(f"  http://{hostname}.local:{args.port}/")
    print(f"  http://{lan_ipv4}:{args.port}/  (direct IPv4 fallback)")
    if lan_ipv6:
        print(f"  http://[{lan_ipv6}]:{args.port}/  (private IPv6 fallback)")
    if args.network_check:
        print("Network check complete. Camera/server not started.")
        return

    if not MODEL_PATH.is_file():
        raise FileNotFoundError(f"Model not found: {MODEL_PATH}")

    # As in V1.1: avoid importing Pi-specific packages during the network check.
    from picamera2 import Picamera2
    from ultralytics import YOLO

    logs_dir = BASE / "live_wifi_v2_logs" / datetime.now().strftime("session_%Y%m%d_%H%M%S")
    logs_dir.mkdir(parents=True, exist_ok=True)
    event_file = logs_dir / "candidate_events.csv"

    state = DashboardState(args.fire_confidence, args.smoke_alert_confidence)
    shared = SharedFrame()
    password = secrets.token_urlsafe(12)
    handler = make_handler(shared, state, password)
    servers = []
    try:
        servers.append(IPv4ThreadingServer((lan_ipv4, args.port), handler))
        if lan_ipv6:
            try:
                servers.append(IPv6ThreadingServer((lan_ipv6, args.port), handler))
            except OSError as exc:
                print(f"Optional IPv6 listener unavailable: {exc}. IPv4 remains available.")
    except BaseException:
        for server in servers:
            server.server_close()
        raise
    threads = [threading.Thread(target=srv.serve_forever, daemon=True) for srv in servers]

    fire_conf = args.fire_confidence
    smoke_strong_conf = args.smoke_alert_confidence
    show_tentative = True
    last_revision = 0
    history = deque(maxlen=WINDOW_SIZE)
    active = {"fire": False, "smoke": False}
    starts = {"fire": 0, "smoke": 0}
    raw_frames = {"fire": 0, "smoke": 0, "smoke?": 0}
    frames, samples = 0, 0
    smoothed_fps = None
    last_sample = None
    last_canvas = None
    start_time = perf_counter()
    camera = None
    camera_started = False
    server_started = False

    print("SAR DRONE - RASPBERRY PI WIFI AI CAMERA V2")
    print("Model:", MODEL_PATH)
    print("Thresholds: FIRE", fire_conf, "SMOKE", smoke_strong_conf,
          "TENTATIVE", TENTATIVE_CONF)
    print("Temporal filter: 3 of 5 sampled frames, IoU >= 0.30")
    print("Session event log:", event_file)
    print("EXPERIMENTAL detection candidates; not verified emergency alerts.")
    print("WARNING: Basic authentication over HTTP is not encrypted. Trusted LAN only.")
    model = YOLO(str(MODEL_PATH))
    print("Classes:", model.names)

    with event_file.open("w", newline="", encoding="utf-8") as log:
        writer = csv.writer(log)
        writer.writerow(["timestamp", "elapsed_s", "frame", "class", "event", "reason",
                         "fire_threshold", "smoke_threshold"])

        def record(category, event, reason):
            writer.writerow([datetime.now().isoformat(timespec="seconds"),
                             f"{perf_counter() - start_time:.2f}", frames, category,
                             event, reason, f"{fire_conf:.2f}", f"{smoke_strong_conf:.2f}"])
            log.flush()
            print(f"{category.upper()} candidate {event} ({reason})")

        try:
            camera = Picamera2()
            camera.configure(camera.create_preview_configuration(
                main={"size": CAPTURE_SIZE, "format": "RGB888"}
            ))
            camera.start()
            camera_started = True
            sleep(1)
            # Verify camera actually supplies image data before saying stream is running.
            frame = camera.capture_array()
            if frame is None or frame.size == 0:
                raise RuntimeError("Camera produced no image frames")
            for thread in threads:
                thread.start()
            server_started = True
            state.update_stats(running=True)
            print("\nLIVE DASHBOARD IS RUNNING")
            print("From Windows, open the URL shown above.")
            print("Browser login username: sar")
            print("Browser login password:", password)
            print("This password is regenerated each time the program starts.")
            print("Press Ctrl+C ONCE on the Pi to stop; do not share your password.")

            while True:
                frame_start = perf_counter()
                frame = camera.capture_array()
                settings, revision = state.snapshot_settings()
                if revision != last_revision:
                    thresholds_changed = (fire_conf != settings["fire_conf"] or
                                          smoke_strong_conf != settings["smoke_conf"])
                    if thresholds_changed:
                        for category in ("fire", "smoke"):
                            if active[category]:
                                active[category] = False
                                record(category, "END", "THRESHOLD_CHANGE")
                        history.clear()
                        last_sample = None
                        fire_conf = settings["fire_conf"]
                        smoke_strong_conf = settings["smoke_conf"]
                        record("settings", "UPDATE", "BROWSER_THRESHOLD_CHANGE")
                    show_tentative = settings["show_tentative"]
                    last_revision = revision

                # Infer all classes at 0.10 so tentative-smoke results remain available.
                result = model.predict(source=frame, imgsz=512, conf=TENTATIVE_CONF,
                                       device="cpu", verbose=False)[0]
                frames += 1
                boxes = {"fire": [], "smoke": []}
                flags = {"fire": False, "smoke": False, "smoke?": False}
                annotations = []
                for box in result.boxes:
                    label = str(model.names[int(box.cls.item())]).lower()
                    score = float(box.conf.item())
                    coords = tuple(map(float, box.xyxy[0].tolist()))
                    if label == "fire" and score >= fire_conf:
                        boxes["fire"].append(coords)
                        flags["fire"] = True
                        annotations.append((coords, f"FIRE {score:.2f}", RED))
                    elif label == "smoke" and score >= smoke_strong_conf:
                        boxes["smoke"].append(coords)
                        flags["smoke"] = True
                        annotations.append((coords, f"SMOKE {score:.2f}", BLUE))
                    elif label == "smoke" and score >= TENTATIVE_CONF:
                        flags["smoke?"] = True
                        if show_tentative:
                            annotations.append((coords, f"SMOKE? {score:.2f}", YELLOW))

                for category in raw_frames:
                    raw_frames[category] += int(flags[category])

                now = perf_counter()
                if last_sample is None or now - last_sample >= SAMPLE_INTERVAL:
                    history.append(boxes)
                    samples += 1
                    last_sample = now
                    for category in ("fire", "smoke"):
                        is_active = has_persistent_location(history, category)
                        if is_active != active[category]:
                            active[category] = is_active
                            if is_active:
                                starts[category] += 1
                                record(category, "START", "3_OF_5_MATCH")
                            else:
                                record(category, "END", "NO_LONGER_3_OF_5")

                display = cv2.resize(frame, DISPLAY_SIZE)
                scale_x = DISPLAY_SIZE[0] / frame.shape[1]
                scale_y = DISPLAY_SIZE[1] / frame.shape[0]
                for coords, caption, color in annotations:
                    x1, y1, x2, y2 = coords
                    a = (int(x1 * scale_x), int(y1 * scale_y))
                    b = (int(x2 * scale_x), int(y2 * scale_y))
                    cv2.rectangle(display, a, b, color, 2)
                    draw_text(display, caption, (a[0], max(24, a[1] - 7)), color, 0.65, 2)

                canvas = np.full((HEADER_HEIGHT + DISPLAY_SIZE[1] + FOOTER_HEIGHT,
                                  DISPLAY_SIZE[0], 3), BACKGROUND, dtype=np.uint8)
                canvas[HEADER_HEIGHT:HEADER_HEIGHT + DISPLAY_SIZE[1], :] = display
                base = HEADER_HEIGHT + DISPLAY_SIZE[1]
                fps_text = f"{smoothed_fps:.1f}" if smoothed_fps is not None else "--"
                draw_text(canvas, "SAR DRONE / WIFI AI CAMERA V2", (15, 27), WHITE, 0.74, 2)
                draw_text(canvas, f"FPS {fps_text}  |  FIRE >= {fire_conf:.2f}"
                          f"  |  SMOKE >= {smoke_strong_conf:.2f}"
                          f"  |  TENTATIVE >= {TENTATIVE_CONF:.2f}",
                          (16, 56), GRAY, 0.53, 1)
                draw_text(canvas, f"RAW FRAMES Fire: {raw_frames['fire']}   "
                          f"Strong smoke: {raw_frames['smoke']}   "
                          f"Tentative smoke: {raw_frames['smoke?']}   Samples: {samples}",
                          (15, base + 25), WHITE, 0.53, 1)
                categories = [c.upper() for c in ("fire", "smoke") if active[c]]
                status = " + ".join(categories) if categories else "NONE"
                draw_text(canvas, f"PERSISTENT CANDIDATE: {status}  |  NOT VERIFIED",
                          (15, base + 52), YELLOW if categories else GRAY, 0.58, 2)
                draw_text(canvas, "Browser controls active  |  Experimental model  |  Ctrl+C on Pi",
                          (15, base + 79), GRAY, 0.47, 1)

                last_canvas = canvas
                ok, encoded = cv2.imencode(".jpg", canvas,
                                           [cv2.IMWRITE_JPEG_QUALITY, 75])
                if ok:
                    shared.publish(encoded.tobytes())

                if state.take_screenshot_request():
                    destination = logs_dir / ("screenshot_" +
                        datetime.now().strftime("%H%M%S_%f") + ".jpg")
                    if cv2.imwrite(str(destination), canvas):
                        state.complete_screenshot(path=destination)
                        print("Screenshot saved:", destination)
                    else:
                        state.complete_screenshot(error="Unable to save screenshot on Pi")

                elapsed = max(0.001, perf_counter() - frame_start)
                fps = 1.0 / elapsed
                smoothed_fps = (fps if smoothed_fps is None
                                else 0.85 * smoothed_fps + 0.15 * fps)
                state.update_stats(
                    running=True, fps=round(smoothed_fps, 1), frames=frames, samples=samples,
                    raw_fire=raw_frames["fire"], strong_smoke=raw_frames["smoke"],
                    tentative_smoke=raw_frames["smoke?"],
                    persistent_fire=active["fire"], persistent_smoke=active["smoke"],
                    persistent_fire_starts=starts["fire"],
                    persistent_smoke_starts=starts["smoke"]
                )
        except KeyboardInterrupt:
            print("Stopped by Ctrl+C.")
        finally:
            state.update_stats(running=False)
            for category in ("fire", "smoke"):
                if active[category]:
                    record(category, "END", "SESSION_END")
            if last_canvas is not None:
                last_frame = logs_dir / "last_annotated_frame.jpg"
                cv2.imwrite(str(last_frame), last_canvas)
                print("Last annotated frame:", last_frame)
            shared.close()
            for server, thread in zip(servers, threads):
                if thread.is_alive():
                    server.shutdown()
                server.server_close()
            if camera is not None:
                if camera_started:
                    camera.stop()
                camera.close()
            print("\nSESSION COMPLETE")
            print("Frames analyzed:", frames)
            print("Temporal samples:", samples)
            print("Raw fire frames:", raw_frames["fire"])
            print("Strong smoke frames:", raw_frames["smoke"])
            print("Tentative smoke frames:", raw_frames["smoke?"])
            print("Persistent FIRE candidate starts:", starts["fire"])
            print("Persistent SMOKE candidate starts:", starts["smoke"])
            print("Event log:", event_file)
            print("Camera closed safely.")


if __name__ == "__main__":
    main()
