#!/usr/bin/env python3
"""SAR Drone Wi-Fi AI Camera V3.1: instrumented Hailo + CPU YOLO stability test.

Based on working Wi-Fi V2 and GitHub uav_demo.py. Both stay unchanged.
- One Hailo/GStreamer Camera Module 3 source; YOLO11n runs in a worker.
- Hailo-8 YOLOv8m person/vehicle detections and CPU YOLO fire/smoke detections.
- Spatial 3-of-5 temporal candidate filter; separate session CSV and screenshots.
- Liveness diagnostics separate camera stalls from CPU inference stalls.
- Hailo owns camera shutdown; no redundant application shutdown attempt.
- Optional timed test uses Hailo's --run-duration instead of SIGINT.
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
import faulthandler
import hmac
import ipaddress
import json
import secrets
import sys
import traceback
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
HEALTH_POLL_SECONDS = 1.0
HEALTH_LOG_SECONDS = 5.0
STALE_AFTER_SECONDS = 3.0
NATIVE_TRACE_HANDLE = None  # Keep faulthandler file open until process exit.

# OpenCV drawing uses BGR colors, consistent with the original V1.1 code.
GREEN = (60, 225, 70)
PURPLE = (205, 115, 220)
RED = (50, 55, 235)
BLUE = (245, 160, 40)
YELLOW = (0, 210, 255)
WHITE = (245, 245, 245)
GRAY = (180, 185, 193)
BACKGROUND = (24, 26, 33)

PAGE = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SAR Drone | Wi-Fi AI Camera V3.1</title>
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
<h1>SAR DRONE / LIVE AI CAMERA V3.1</h1>
<p>Hailo-8 detects people and vehicles; YOLO11n detects fire and smoke on the Pi. Red = fire,
 blue = stronger smoke, yellow = tentative smoke, green = person, purple = vehicle. All detections are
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
<div class="metric"><small>Hailo source frames</small><strong id="sourceFrames">--</strong></div>
<div class="metric"><small>People / vehicles (latest AI frame)</small><strong id="objects">--</strong></div>
</div>
<div class="sub" id="connection">Connecting to Raspberry Pi...</div>
<div class="metric" id="healthCard" style="margin-top:12px">
<small>Camera / AI stream health</small><strong id="health">Waiting for first frame</strong>
<div class="sub" id="healthDetail">Frame age will appear after capture begins.</div>
</div>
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
<p class="info">Changing a fire/smoke threshold resets the 3-of-5 temporal history.
Detection counts continue accumulating for this session.</p>
<h2>Hailo object detection</h2>
<label class="check" for="showObjects">
<input id="showObjects" type="checkbox" checked>Show person and vehicle boxes</label>
<label class="slider" for="objectRange">
<span class="sliderline"><span>Object confidence</span><strong id="objectValue">0.50</strong></span>
<input id="objectRange" type="range" min="0.35" max="0.90" step="0.05" value="0.50"></label>
<p class="info">Object switch hides drawings and counts, but Hailo still performs detection.
Person/vehicle counts refer to the latest processed camera frame, not unique tracked objects.</p>
<button id="save">Save annotated screenshot on Pi</button>
<p id="notice" role="status"></p>
<p class="info"><span id="lastScreenshot">No screenshot saved yet.</span>
 <a id="viewScreenshot" href="/saved-screenshot.jpg" target="_blank" rel="noopener" hidden>View saved screenshot</a></p>
<p class="info">Only use this HTTP viewer on a trusted local network. Your
browser login protects against casual access, but HTTP does not encrypt passwords or video.</p>
</section></div>
<footer>Use --test-seconds 180 for an automatic 3-minute shutdown test, or press Ctrl+C
once. V3.1 records camera/AI frame ages separately in a session health log.</footer>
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
$('showObjects').addEventListener('change',()=>changeSettings({show_objects:$('showObjects').checked}));
$('objectRange').addEventListener('input',()=>{$('objectValue').textContent=Number($('objectRange').value).toFixed(2);editing=true;});
$('objectRange').addEventListener('change',()=>changeSettings({object_conf:Number($('objectRange').value)}));
$('save').onclick=async()=>{
 $('save').disabled=true;notice('Requesting screenshot...');
 try{await request('/api/screenshot',{method:'POST',headers:{'Content-Type':'application/json','X-SAR-UI':'1'},body:'{}'});
 notice('Screenshot queued; waiting for a processed frame.');}
 catch(err){notice('Screenshot failed: '+err.message);}
 finally{$('save').disabled=false;}
};
async function poll(){
 try{const s=await request('/api/status');
 $('connection').textContent=s.running?'Connected · Pi processing loop active':'Camera starting / stopped';
 const ageLabel = n => n == null ? 'no frame yet' : Number(n).toFixed(1)+' s';
 $('health').textContent=s.health_state||'Starting';
 $('health').className=(s.health_state==='CAMERA STALE'||s.health_state==='AI STREAM STALE')?'bad':'good';
 $('healthDetail').textContent='Camera frame age: '+ageLabel(s.camera_age_s)+
  ' | Annotated stream age: '+ageLabel(s.dashboard_age_s)+
  ' | Camera source: '+Number(s.camera_fps||0).toFixed(1)+' FPS';
 $('fps').textContent=Number(s.fps||0).toFixed(1)+' FPS';
 $('frames').textContent=Number(s.frames).toLocaleString();
 $('fireStatus').textContent=s.persistent_fire?'ACTIVE (unverified)':'None';
 $('fireStatus').className=s.persistent_fire?'bad':'good';
 $('smokeStatus').textContent=s.persistent_smoke?'ACTIVE (unverified)':'None';
 $('smokeStatus').className=s.persistent_smoke?'warn':'good';
 $('rawFire').textContent=Number(s.raw_fire).toLocaleString();
 $('rawSmoke').textContent=Number(s.strong_smoke).toLocaleString()+' / '+Number(s.tentative_smoke).toLocaleString();
 $('sourceFrames').textContent=Number(s.hailo_frames||0).toLocaleString();
 $('objects').textContent=Number(s.people||0)+' / '+Number(s.vehicles||0);
 if(!editing && !busy && (s.settings_revision!==lastSettingRevision)){
   updateSliders(s.settings.fire_conf,s.settings.smoke_conf);
   $('tentative').checked=s.settings.show_tentative;
   $('showObjects').checked=s.settings.show_objects;
   $('objectRange').value=s.settings.object_conf;
   $('objectValue').textContent=Number(s.settings.object_conf).toFixed(2);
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
        self.last_publish_at = None

    def publish(self, jpg):
        with self.condition:
            self.image = jpg
            self.sequence += 1
            self.last_publish_at = perf_counter()
            self.condition.notify_all()

    def status(self, now=None):
        with self.condition:
            timestamp = self.last_publish_at
            return (None if timestamp is None else max(0, (now or perf_counter()) - timestamp),
                    self.sequence)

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
                         "show_tentative": True, "show_objects": True,
                         "object_conf": 0.50}
        self.revision = 0
        self.stats = {
            "running": False, "fps": 0.0, "frames": 0, "samples": 0,
            "raw_fire": 0, "strong_smoke": 0, "tentative_smoke": 0,
            "persistent_fire": False, "persistent_smoke": False,
            "persistent_fire_starts": 0, "persistent_smoke_starts": 0,
            "hailo_frames": 0, "people": 0, "vehicles": 0,
            "camera_age_s": None, "dashboard_age_s": None,
            "camera_fps": 0.0, "health_state": "STARTING",
            "inference_ms": 0.0, "frame_process_ms": 0.0,
            "skipped_source_frames": 0,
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
    allowed = {"fire_conf", "smoke_conf", "show_tentative", "show_objects", "object_conf"}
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
    if "show_objects" in body:
        if not isinstance(body["show_objects"], bool):
            raise ValueError("show_objects must be true or false")
        changes["show_objects"] = body["show_objects"]
    if "object_conf" in body:
        value = body["object_conf"]
        if isinstance(value, bool) or not isinstance(value, (float, int)):
            raise ValueError("object_conf must be numeric")
        if not 0.35 <= float(value) <= 0.95:
            raise ValueError("object_conf must be between 0.35 and 0.95")
        changes["object_conf"] = round(float(value), 3)
    return changes


def make_handler(shared, state, password):
    class CameraHandler(BaseHTTPRequestHandler):
        server_version = "SARCameraV3.1"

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
            self.send_header("WWW-Authenticate", 'Basic realm="SAR Drone Pi Camera V3"')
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



# Object labels match the original GitHub uav_demo.py; bicycle is included
# for the search-and-rescue use case. Hailo postprocessing may produce more
# object classes, but we intentionally ignore the others.
OBJECT_CLASSES = {"person", "car", "truck", "motorcycle", "bus", "boat", "bicycle"}


class LatestHailoFrame:
    """One-frame mailbox: newer camera frames replace unprocessed frames.

    This is intentionally non-blocking for the GStreamer callback. The YOLO
    worker works on snapshots; it NEVER accesses Picamera2 or Hailo buffers.
    """
    def __init__(self):
        self.condition = threading.Condition()
        self.packet = None
        self.sequence = 0
        self.closed = False
        self.source_frames = 0
        self.last_offer_at = None

    def offer(self, frame_bgr, detections):
        with self.condition:
            self.source_frames += 1
            self.sequence += 1
            self.last_offer_at = perf_counter()
            self.packet = (frame_bgr, detections)
            self.condition.notify()

    def status(self, now=None):
        with self.condition:
            timestamp = self.last_offer_at
            return (self.source_frames,
                    None if timestamp is None else max(0, (now or perf_counter()) - timestamp))

    def next_packet(self, previous):
        with self.condition:
            self.condition.wait_for(
                lambda: self.closed or self.sequence != previous, timeout=1.0
            )
            if self.closed:
                return None, previous
            if self.sequence == previous:
                return None, previous
            return self.packet, self.sequence

    def stop(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()


# The import paths are injected by main() when the camera is launched; the
# network check remains independent of Pi-specific Hailo imports.
def make_hailo_app_class(mailbox):
    from uav_demo import UAVDemoApp, bbox_pixels
    from gi.repository import Gst
    import hailo
    from hailo_apps.python.core.common.buffer_utils import get_numpy_from_buffer

    class SARV3HailoApp(UAVDemoApp):
        """Use Hailo's working pipeline; override only its frame callback.

        No second Picamera2() instance and no OpenCV HDMI window are opened.
        """
        def on_new_sample(self, sink):
            sample = sink.emit("pull-sample")
            if sample is None:
                return Gst.FlowReturn.OK
            buffer = sample.get_buffer()
            caps = sample.get_caps()
            if buffer is None or caps is None:
                return Gst.FlowReturn.OK
            try:
                structure = caps.get_structure(0)
                fmt = structure.get_value("format")
                width = int(structure.get_value("width"))
                height = int(structure.get_value("height"))
                # Same RGB -> BGR convention as working uav_demo.py.
                rgb = get_numpy_from_buffer(buffer, fmt, width, height)
                frame_bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                # Resize while the Gst buffer is valid. The resulting image
                # owns its memory and remains valid after this callback exits.
                frame_bgr = cv2.resize(frame_bgr, CAPTURE_SIZE)
                roi = hailo.get_roi_from_buffer(buffer)
                objects = roi.get_objects_typed(hailo.HAILO_DETECTION)
                detected = []
                for obj in objects:
                    label = str(obj.get_label() or "").strip().lower()
                    if label not in OBJECT_CLASSES:
                        continue
                    confidence = float(obj.get_confidence())
                    corners = bbox_pixels(obj.get_bbox(), CAPTURE_SIZE[0], CAPTURE_SIZE[1])
                    if corners is not None:
                        detected.append((corners, label, confidence))
                mailbox.offer(frame_bgr, detected)
            except Exception as exc:
                # Do not let a frame-specific metadata error crash GStreamer.
                # Errors are bounded to avoid log floods.
                failures = getattr(self, "_sar_callback_errors", 0) + 1
                self._sar_callback_errors = failures
                if failures <= 5 or failures % 100 == 0:
                    print(f"Hailo frame callback error #{failures}: {exc}")
            return Gst.FlowReturn.OK

    return SARV3HailoApp


def fire_smoke_worker(mailbox, shared, state, logs_dir, event_file, stop_flag):
    """Run YOLO on selected frames from Hailo's single camera source."""
    from ultralytics import YOLO
    model = YOLO(str(MODEL_PATH))

    settings, last_revision = state.snapshot_settings()
    fire_conf = settings["fire_conf"]
    smoke_strong_conf = settings["smoke_conf"]
    show_tentative = settings["show_tentative"]
    history = deque(maxlen=WINDOW_SIZE)
    active = {"fire": False, "smoke": False}
    starts = {"fire": 0, "smoke": 0}
    raw_frames = {"fire": 0, "smoke": 0, "smoke?": 0}
    frames = samples = 0
    smoothed_fps = last_sample = last_canvas = None
    start_time = perf_counter()
    previous_sequence = -1

    with event_file.open("w", newline="", encoding="utf-8") as logfile:
        writer = csv.writer(logfile)
        writer.writerow(["timestamp", "elapsed_s", "frame", "class", "event", "reason",
                         "fire_threshold", "smoke_threshold"])

        def record(category, event, reason):
            writer.writerow([datetime.now().isoformat(timespec="seconds"),
                             f"{perf_counter() - start_time:.2f}", frames, category,
                             event, reason, f"{fire_conf:.2f}", f"{smoke_strong_conf:.2f}"])
            logfile.flush()
            print(f"{category.upper()} candidate {event} ({reason})")

        try:
            while not stop_flag.is_set():
                packet, sequence = mailbox.next_packet(previous_sequence)
                if packet is None:
                    continue
                previous_sequence = sequence
                frame_start = perf_counter()
                frame, hailo_objects = packet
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

                inference_start = perf_counter()
                result = model.predict(source=frame, imgsz=512, conf=TENTATIVE_CONF,
                                       device="cpu", verbose=False)[0]
                inference_duration_ms = (perf_counter() - inference_start) * 1000.0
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

                person_count = vehicle_count = 0
                if settings["show_objects"]:
                    for coords, label, confidence in hailo_objects:
                        if confidence < settings["object_conf"]:
                            continue
                        color = GREEN if label == "person" else PURPLE
                        annotations.append((coords, f"{label.upper()} {confidence:.2f}", color))
                        if label == "person":
                            person_count += 1
                        else:
                            vehicle_count += 1

                display = cv2.resize(frame, DISPLAY_SIZE)
                scale_x = DISPLAY_SIZE[0] / frame.shape[1]
                scale_y = DISPLAY_SIZE[1] / frame.shape[0]
                for coords, caption, color in annotations:
                    x1, y1, x2, y2 = coords
                    a = (int(x1 * scale_x), int(y1 * scale_y))
                    b = (int(x2 * scale_x), int(y2 * scale_y))
                    cv2.rectangle(display, a, b, color, 2)
                    draw_text(display, caption, (a[0], max(24, a[1] - 7)), color, 0.62, 2)

                canvas = np.full((HEADER_HEIGHT + DISPLAY_SIZE[1] + FOOTER_HEIGHT,
                                  DISPLAY_SIZE[0], 3), BACKGROUND, dtype=np.uint8)
                canvas[HEADER_HEIGHT:HEADER_HEIGHT + DISPLAY_SIZE[1], :] = display
                base = HEADER_HEIGHT + DISPLAY_SIZE[1]
                fps_text = f"{smoothed_fps:.1f}" if smoothed_fps is not None else "--"
                draw_text(canvas, "SAR DRONE / WIFI AI CAMERA V3.1", (15, 27), WHITE, 0.74, 2)
                draw_text(canvas, f"YOLO FPS {fps_text} | FIRE >= {fire_conf:.2f}"
                          f" | SMOKE >= {smoke_strong_conf:.2f}"
                          f" | OBJECT >= {settings['object_conf']:.2f}",
                          (16, 56), GRAY, 0.53, 1)
                draw_text(canvas, f"Fire frames: {raw_frames['fire']}  Strong smoke: "
                          f"{raw_frames['smoke']}  Tentative: {raw_frames['smoke?']}"
                          f"  |  People: {person_count}  Vehicles: {vehicle_count}",
                          (15, base + 25), WHITE, 0.51, 1)
                categories = [c.upper() for c in ("fire", "smoke") if active[c]]
                status = " + ".join(categories) if categories else "NONE"
                draw_text(canvas, f"PERSISTENT FIRE/SMOKE CANDIDATE: {status} | NOT VERIFIED",
                          (15, base + 52), YELLOW if categories else GRAY, 0.54, 2)
                draw_text(canvas, "Hailo objects + CPU YOLO | Browser controls | Ctrl+C on Pi",
                          (15, base + 79), GRAY, 0.48, 1)
                last_canvas = canvas
                ok, encoded = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 75])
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
                smoothed_fps = fps if smoothed_fps is None else 0.85 * smoothed_fps + 0.15 * fps
                state.update_stats(
                    running=True, fps=round(smoothed_fps, 1), frames=frames, samples=samples,
                    inference_ms=round(inference_duration_ms, 1),
                    frame_process_ms=round(elapsed * 1000, 1),
                    skipped_source_frames=max(0, mailbox.source_frames - frames),
                    hailo_frames=mailbox.source_frames, people=person_count,
                    vehicles=vehicle_count, raw_fire=raw_frames["fire"],
                    strong_smoke=raw_frames["smoke"], tentative_smoke=raw_frames["smoke?"],
                    persistent_fire=active["fire"], persistent_smoke=active["smoke"],
                    persistent_fire_starts=starts["fire"], persistent_smoke_starts=starts["smoke"]
                )
        except Exception as exc:
            state.update_stats(last_error=f"YOLO worker stopped: {exc}")
            print("YOLO worker error:", exc)
            traceback.print_exc()
        finally:
            state.update_stats(running=False)
            for category in ("fire", "smoke"):
                if active[category]:
                    record(category, "END", "SESSION_END")
            if last_canvas is not None:
                last_frame = logs_dir / "last_annotated_frame.jpg"
                cv2.imwrite(str(last_frame), last_canvas)
                print("Last annotated frame:", last_frame)
            print("\nSESSION COMPLETE")
            print("Hailo camera source frames:", mailbox.source_frames)
            print("YOLO frames analyzed:", frames)
            print("Temporal samples:", samples)
            print("Raw fire frames:", raw_frames["fire"])
            print("Strong smoke frames:", raw_frames["smoke"])
            print("Tentative smoke frames:", raw_frames["smoke?"])
            print("Persistent FIRE candidate starts:", starts["fire"])
            print("Persistent SMOKE candidate starts:", starts["smoke"])
            print("Event log:", event_file)


def monitor_health(mailbox, shared, state, stop_flag, logs_dir):
    """Independent 1 Hz status check and 5 s CSV log.

    Camera source age and annotated stream age are measured separately so that
    a CPU inference stall is not mistaken for a CSI cable failure. No automatic
    camera restart is attempted. Startup waits up to 10 s for the first frame.
    """
    destination = logs_dir / "stream_health.csv"
    started = perf_counter()
    previous_t = started
    previous_frames = 0
    next_csv = started
    previous_health = None
    with destination.open("w", newline="", encoding="utf-8", buffering=1) as file:
        writer = csv.writer(file)
        writer.writerow(["timestamp", "elapsed_s", "camera_frames", "camera_fps",
                         "yolo_frames", "yolo_fps", "camera_age_s", "dashboard_age_s",
                         "inference_ms", "frame_process_ms", "dropped_approx", "health_state"])
        while not stop_flag.is_set():
            now = perf_counter()
            camera_frames, camera_age = mailbox.status(now)
            dashboard_age, _seq = shared.status(now)
            dt = max(0.001, now - previous_t)
            camera_fps = max(0, camera_frames - previous_frames) / dt
            previous_t, previous_frames = now, camera_frames
            stats = state.snapshot_status()
            if camera_age is None:
                health = "WAITING CAMERA" if now - started < 10 else "CAMERA STALE"
            elif camera_age > STALE_AFTER_SECONDS:
                health = "CAMERA STALE"
            elif dashboard_age is None:
                health = "WAITING AI" if now - started < 15 else "AI STREAM STALE"
            elif dashboard_age > STALE_AFTER_SECONDS:
                health = "AI STREAM STALE"
            else:
                health = "LIVE"
            state.update_stats(camera_age_s=None if camera_age is None else round(camera_age, 2),
                               dashboard_age_s=None if dashboard_age is None else round(dashboard_age, 2),
                               camera_fps=round(camera_fps, 1), health_state=health)
            if health != previous_health:
                print(f"STREAM HEALTH: {health} (camera age: {camera_age}, "
                      f"annotated age: {dashboard_age})", flush=True)
                previous_health = health
            if now >= next_csv:
                writer.writerow([datetime.now().isoformat(timespec="seconds"),
                                 round(now - started, 1), camera_frames,
                                 round(camera_fps, 1), stats["frames"],
                                 stats["fps"],
                                 "" if camera_age is None else round(camera_age, 2),
                                 "" if dashboard_age is None else round(dashboard_age, 2),
                                 stats["inference_ms"], stats["frame_process_ms"],
                                 max(0, camera_frames - stats["frames"]), health])
                next_csv = now + HEALTH_LOG_SECONDS
            stop_flag.wait(HEALTH_POLL_SECONDS)
    print("Stream health log:", destination, flush=True)


def main():
    parser = argparse.ArgumentParser(description="SAR Drone V3.1: instrumented Hailo + CPU YOLO")
    parser.add_argument("--interface", default="wlan0", help="Trusted Wi-Fi interface")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--network-check", action="store_true")
    parser.add_argument("--test-seconds", type=int, default=0,
                        help="Optional timed test using Hailo --run-duration; 0 = until Ctrl+C")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Port must be 1024-65535")
    if not 0 <= args.test_seconds <= 3600:
        parser.error("--test-seconds must be between 0 and 3600")

    lan_ipv4, lan_ipv6 = private_interface_addresses(args.interface)
    hostname = socket.gethostname().strip() or "raspberrypi"
    print("SAR DRONE V3.1 - PRIVATE WIFI ADDRESSES")
    print("Interface:", args.interface)
    print("Private IPv4:", lan_ipv4)
    print("Private IPv6 ULA:", lan_ipv6 or "not available")
    print(f"Browser: http://{hostname}.local:{args.port}/")
    print(f"IPv4 fallback: http://{lan_ipv4}:{args.port}/")
    if args.network_check:
        print("Network check complete; camera not started.")
        return

    if not MODEL_PATH.is_file():
        raise FileNotFoundError(f"Fire/smoke model not found: {MODEL_PATH}")
    object_hef = Path("/usr/local/hailo/resources/models/hailo8/yolov8m.hef")
    if not object_hef.is_file():
        raise FileNotFoundError(f"Hailo model not found: {object_hef}")
    demo_src = Path.home() / "SAR-AI-Camera" / "src"
    hailo_src = Path.home() / "hailo-apps"
    if not (demo_src / "uav_demo.py").is_file():
        raise FileNotFoundError("Original uav_demo.py not found; check ~/SAR-AI-Camera/src/")
    sys.path.insert(0, str(demo_src))
    sys.path.insert(0, str(hailo_src))

    state = DashboardState()
    shared = SharedFrame()
    mailbox = LatestHailoFrame()
    stop_flag = threading.Event()
    password = secrets.token_urlsafe(12)
    logs_dir = BASE / "live_wifi_v3_1_logs" / datetime.now().strftime("session_%Y%m%d_%H%M%S")
    logs_dir.mkdir(parents=True, exist_ok=True)
    event_file = logs_dir / "candidate_events.csv"
    # Preserve all Python thread tracebacks if a native library aborts at exit.
    # Keep file open through interpreter finalization.
    global NATIVE_TRACE_HANDLE
    NATIVE_TRACE_HANDLE = (logs_dir / "native_fault_trace.log").open("a", encoding="utf-8")
    faulthandler.enable(file=NATIVE_TRACE_HANDLE, all_threads=True)
    shutdown_trace = logs_dir / "shutdown_trace.log"

    def shutdown_note(message):
        line = datetime.now().isoformat(timespec="seconds") + " " + message
        print("V3.1:", message, flush=True)
        with shutdown_trace.open("a", encoding="utf-8") as file:
            file.write(line + "\n")

    handler = make_handler(shared, state, password)
    servers = []
    try:
        servers.append(IPv4ThreadingServer((lan_ipv4, args.port), handler))
        if lan_ipv6:
            try:
                servers.append(IPv6ThreadingServer((lan_ipv6, args.port), handler))
            except OSError as exc:
                print(f"Optional IPv6 listener unavailable: {exc}. IPv4 still available.")
    except BaseException:
        for server in servers:
            server.server_close()
        raise
    server_threads = [threading.Thread(target=server.serve_forever, daemon=True)
                      for server in servers]
    worker = threading.Thread(target=fire_smoke_worker,
                              args=(mailbox, shared, state, logs_dir, event_file, stop_flag),
                              daemon=True, name="fire_smoke_worker")
    monitor = threading.Thread(target=monitor_health,
                               args=(mailbox, shared, state, stop_flag, logs_dir),
                               daemon=True, name="stream_health_monitor")
    app = None
    saved_argv = sys.argv[:]
    # Hailo's own app.run() performs pipeline shutdown, thread joins and then
    # calls sys.exit(). Do not call app.shutdown() again after it returns.
    try:
        hailo_argv = [str(demo_src / "uav_demo.py"), "--input", "rpi"]
        if args.test_seconds:
            hailo_argv += ["--run-duration", str(args.test_seconds)]
        sys.argv = hailo_argv
        HailoApp = make_hailo_app_class(mailbox)
        from poster_demo import PosterDemoData
        user_data = PosterDemoData()
        app = HailoApp(user_data)
        sys.argv = saved_argv
        worker.start()
        monitor.start()
        for thread in server_threads:
            thread.start()
        print("\nSAR DRONE V3.1 - STABILITY TEST (HAILO + FIRE/SMOKE)")
        print("Hailo object model:", object_hef)
        print("Fire/smoke model:", MODEL_PATH)
        print("Event log:", event_file)
        print("Health CSV:", logs_dir / "stream_health.csv")
        print("Shutdown trace:", shutdown_trace)
        print("Browser login username: sar")
        print("Browser login password:", password)
        print("Keep this password private; regenerated each run.")
        print("Use only on your trusted local network; HTTP is NOT encrypted.")
        print("Browser:", f"http://{hostname}.local:{args.port}/")
        if args.test_seconds:
            print(f"Timed test: {args.test_seconds} seconds (Hailo automatic shutdown)")
        else:
            print("Press Ctrl+C ONCE to request Hailo shutdown.")
        shutdown_note("START_HAILO_RUN")
        app.run()
        shutdown_note("HAILO_RUN_RETURNED")
    except SystemExit as exc:
        # Hailo's own run() intentionally calls sys.exit(0) after camera cleanup.
        shutdown_note(f"HAILO_RUN_EXITED code={exc.code!r}")
        if exc.code not in (0, None):
            state.update_stats(last_error=f"Hailo exited with code {exc.code}")
    except KeyboardInterrupt:
        shutdown_note("KEYBOARD_INTERRUPT_IN_MAIN")
        if app is not None and not getattr(app, "_shutting_down", False):
            try:
                # Fallback only if the Hailo signal handler did not handle it.
                app.shutdown()
            except Exception as exc:
                shutdown_note(f"HAILO_FALLBACK_SHUTDOWN_ERROR {exc}")
    except Exception as exc:
        shutdown_note(f"HAILO_RUN_EXCEPTION {type(exc).__name__}: {exc}")
        if app is not None and not getattr(app, "_shutting_down", False):
            try:
                app.shutdown()
            except Exception as shutdown_exc:
                shutdown_note(f"HAILO_ERROR_SHUTDOWN_FAILURE {shutdown_exc}")
        raise
    finally:
        sys.argv = saved_argv
        shutdown_note("STOP_WORKER_REQUESTED")
        stop_flag.set()
        mailbox.stop()
        if worker.is_alive():
            worker.join(timeout=15)
        if worker.is_alive():
            shutdown_note("WARNING_WORKER_STILL_ALIVE_AFTER_15S")
        else:
            shutdown_note("WORKER_FINISHED")
        if monitor.is_alive():
            monitor.join(timeout=3)
        shared.close()
        for server, thread in zip(servers, server_threads):
            if thread.is_alive():
                server.shutdown()
            server.server_close()
            if thread.is_alive():
                thread.join(timeout=3)
        state.update_stats(running=False, health_state="STOPPED")
        shutdown_note("PYTHON_CLEANUP_COMPLETE; HAILO_SHUTDOWN_MANAGED_BY_FRAMEWORK")
        print("Session diagnostic folder:", logs_dir, flush=True)


if __name__ == "__main__":
    main()
