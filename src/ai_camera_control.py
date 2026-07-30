#!/usr/bin/env python3
from __future__ import annotations

import csv
import glob
import json
import os
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

ROOT = Path("/mnt/ai-camera-usb/parking_surveillance")
NORMAL = ROOT / "normal"
PROTECTED = ROOT / "protected"
HEALTH = ROOT / "health"
MODE_FILE = Path("/run/ai-camera/mode")
WATCHDOG_FILE = Path("/run/ai-camera/watchdog.json")


def command(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )


def service_state(name: str) -> str:
    result = command("systemctl", "is-active", name)
    return result.stdout.strip() or "unknown"


def format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def event_size(path: Path) -> int:
    total = 0
    try:
        for item in path.rglob("*"):
            if item.is_file():
                total += item.stat().st_size
    except OSError:
        pass
    return total


def event_status(path: Path) -> str:
    for candidate in (path / "event.json", path / "metadata.json"):
        try:
            value = json.loads(candidate.read_text()).get("status")
            if value:
                return str(value)
        except (OSError, json.JSONDecodeError):
            continue
    return "protected" if path.parent == PROTECTED else "completed"


def list_events() -> list[tuple[str, str, str, str, str]]:
    rows = []
    for category, root in (("Normal", NORMAL), ("Protected", PROTECTED)):
        if not root.exists():
            continue
        for path in root.iterdir():
            if not path.is_dir():
                continue
            try:
                modified = datetime.fromtimestamp(path.stat().st_mtime).strftime(
                    "%Y-%m-%d %I:%M:%S %p"
                )
            except OSError:
                modified = "unknown"
            rows.append(
                (
                    modified,
                    category,
                    event_status(path),
                    format_size(event_size(path)),
                    str(path),
                )
            )
    rows.sort(key=lambda row: row[0], reverse=True)
    return rows


def health_summary() -> str:
    files = sorted(HEALTH.glob("health_*.csv"), key=lambda path: path.stat().st_mtime)
    if not files:
        return "No health CSV files found."
    path = files[-1]
    try:
        with path.open(newline="") as stream:
            rows = list(csv.DictReader(stream))
    except OSError as exc:
        return f"Could not read {path.name}: {exc}"
    if not rows:
        return f"{path.name} is empty."

    temps = [float(row.get("temp_c", 0) or 0) for row in rows]
    loads = [float(row.get("load_1m", 0) or 0) for row in rows]
    inactive = sum(row.get("camera_service") != "active" for row in rows)
    active_power = 0
    for row in rows:
        try:
            value = int((row.get("throttled") or "0").replace("0x", ""), 16)
        except ValueError:
            value = 0
        if value & 0x5:
            active_power += 1
    return "\n".join(
        [
            f"File: {path.name}",
            f"Samples: {len(rows)}",
            f"First: {rows[0].get('timestamp', '')}",
            f"Last: {rows[-1].get('timestamp', '')}",
            f"Temperature: {min(temps):.1f} to {max(temps):.1f} C",
            f"Maximum load: {max(loads):.2f}",
            f"Camera inactive samples: {inactive}",
            f"Active undervoltage/throttling samples: {active_power}",
        ]
    )


class CameraControl(Gtk.Window):
    def __init__(self) -> None:
        super().__init__(title="AI Camera Control")
        self.set_default_size(920, 620)
        self.set_border_width(12)
        self.connect("destroy", Gtk.main_quit)

        notebook = Gtk.Notebook()
        self.add(notebook)
        notebook.append_page(self._status_page(), Gtk.Label(label="Status"))
        notebook.append_page(self._events_page(), Gtk.Label(label="Recordings"))
        notebook.append_page(self._diagnostics_page(), Gtk.Label(label="Diagnostics"))

        self.refresh_all()
        GLib.timeout_add_seconds(3, self.refresh_status)

    def _status_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        grid = Gtk.Grid(column_spacing=18, row_spacing=8)
        box.pack_start(grid, False, False, 0)
        self.status_labels = {}
        fields = [
            ("Mode", "mode"),
            ("Surveillance", "camera_service"),
            ("Health logger", "health_service"),
            ("Field watchdog", "watchdog_service"),
            ("Pipeline", "pipeline"),
            ("Camera", "camera"),
            ("Hailo", "hailo"),
            ("Recording USB", "usb"),
            ("Temperature", "temperature"),
            ("Power", "power"),
            ("Free storage", "storage"),
        ]
        for row, (label, key) in enumerate(fields):
            title = Gtk.Label(label=label + ":", xalign=1)
            title.get_style_context().add_class("dim-label")
            value = Gtk.Label(label="Checking...", xalign=0)
            value.set_selectable(True)
            grid.attach(title, 0, row, 1, 1)
            grid.attach(value, 1, row, 1, 1)
            self.status_labels[key] = value

        buttons = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4)
        box.pack_start(buttons, False, False, 8)
        for label, action in (
            ("Start Surveillance", "start"),
            ("Stop Surveillance", "stop"),
            ("Restart Surveillance", "restart"),
            ("Prepare for Field", "prepare-field"),
            ("Reboot", "reboot"),
            ("Shut Down", "poweroff"),
        ):
            button = Gtk.Button(label=label)
            button.connect("clicked", self.on_action, action)
            buttons.add(button)
        return box

    def _events_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.event_store = Gtk.ListStore(str, str, str, str, str)
        self.event_view = Gtk.TreeView(model=self.event_store)
        for index, title in enumerate(("Time", "Category", "Status", "Size")):
            renderer = Gtk.CellRendererText()
            column = Gtk.TreeViewColumn(title, renderer, text=index)
            column.set_resizable(True)
            self.event_view.append_column(column)
        scroll = Gtk.ScrolledWindow()
        scroll.add(self.event_view)
        box.pack_start(scroll, True, True, 0)

        controls = Gtk.Box(spacing=8)
        box.pack_start(controls, False, False, 0)
        for label, callback in (
            ("Refresh", self.refresh_events),
            ("Play Selected", self.play_selected),
            ("Open Folder", self.open_selected),
        ):
            button = Gtk.Button(label=label)
            button.connect("clicked", callback)
            controls.pack_start(button, False, False, 0)
        return box

    def _diagnostics_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        refresh = Gtk.Button(label="Refresh Diagnostics")
        refresh.connect("clicked", self.refresh_diagnostics)
        box.pack_start(refresh, False, False, 0)
        self.diagnostics = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        scroll = Gtk.ScrolledWindow()
        scroll.add(self.diagnostics)
        box.pack_start(scroll, True, True, 0)
        return box

    def selected_event(self) -> Path | None:
        model, selected = self.event_view.get_selection().get_selected()
        if selected is None:
            self.message("Select an event first.", Gtk.MessageType.INFO)
            return None
        return Path(model[selected][4])

    def play_selected(self, _button) -> None:
        path = self.selected_event()
        if path is None:
            return
        segments = sorted((path / "segments").glob("*.mkv"))
        if not segments:
            self.message("No MKV segments were found in this event.", Gtk.MessageType.ERROR)
            return
        vlc = shutil.which("vlc") or shutil.which("cvlc")
        if not vlc:
            self.message("VLC is not installed.", Gtk.MessageType.ERROR)
            return
        playlist = Path(tempfile.gettempdir()) / "ai-camera-selected-event.m3u"
        playlist.write_text("#EXTM3U\n" + "\n".join(str(item) for item in segments) + "\n")
        subprocess.Popen([vlc, "--avcodec-hw=none", "--playlist-autostart", str(playlist)])

    def open_selected(self, _button) -> None:
        path = self.selected_event()
        if path is not None:
            subprocess.Popen(["xdg-open", str(path)])

    def on_action(self, _button, action: str) -> None:
        if action in {"reboot", "poweroff", "prepare-field"}:
            dialog = Gtk.MessageDialog(
                transient_for=self,
                modal=True,
                message_type=Gtk.MessageType.QUESTION,
                buttons=Gtk.ButtonsType.OK_CANCEL,
                text={
                    "reboot": "Reboot the Raspberry Pi?",
                    "poweroff": "Shut down the Raspberry Pi?",
                    "prepare-field": (
                        "Run deployment checks and shut down? Disconnect HDMI before "
                        "the next power-on to select Field Mode."
                    ),
                }[action],
            )
            response = dialog.run()
            dialog.destroy()
            if response != Gtk.ResponseType.OK:
                return
        result = command("sudo", "-n", "/usr/local/sbin/ai-camera-ctl", action)
        if result.returncode != 0:
            self.message(result.stdout.strip() or f"Action failed: {action}", Gtk.MessageType.ERROR)
        self.refresh_all()

    def message(self, text: str, kind: Gtk.MessageType) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=kind,
            buttons=Gtk.ButtonsType.OK,
            text=text,
        )
        dialog.run()
        dialog.destroy()

    def refresh_status(self) -> bool:
        mode = MODE_FILE.read_text().strip() if MODE_FILE.exists() else "unknown"
        watchdog = {}
        try:
            watchdog = json.loads(WATCHDOG_FILE.read_text())
        except (OSError, json.JSONDecodeError):
            pass
        power = command("vcgencmd", "get_throttled").stdout.strip()
        temp = command("vcgencmd", "measure_temp").stdout.strip()
        try:
            usage = shutil.disk_usage("/mnt/ai-camera-usb")
            storage = format_size(usage.free)
        except OSError:
            storage = "Unavailable"

        values = {
            "mode": mode.title(),
            "camera_service": service_state("ai-camera-parking.service"),
            "health_service": service_state("ai-camera-health-log.service"),
            "watchdog_service": service_state("ai-camera-field-watchdog.service"),
            "pipeline": str(watchdog.get("pipeline", "not monitored in Maintenance Mode")),
            "camera": "Connected" if Path("/dev/video0").exists() else "Missing",
            "hailo": "Connected" if glob.glob("/dev/hailo*") else "Missing",
            "usb": "Mounted" if os.path.ismount("/mnt/ai-camera-usb") else "Missing",
            "temperature": temp.replace("temp=", ""),
            "power": power.replace("throttled=", ""),
            "storage": storage,
        }
        for key, value in values.items():
            self.status_labels[key].set_text(value)
        return True

    def refresh_events(self, _button=None) -> None:
        self.event_store.clear()
        for row in list_events():
            self.event_store.append(row)

    def refresh_diagnostics(self, _button=None) -> None:
        journal = command(
            "journalctl", "-b", "-1", "--no-pager", "-n", "120", "-o", "short-iso"
        ).stdout
        watchdog = ""
        try:
            watchdog = WATCHDOG_FILE.read_text()
        except OSError:
            watchdog = "No current watchdog state."
        text = (
            "===== LATEST HEALTH SUMMARY =====\n"
            + health_summary()
            + "\n\n===== WATCHDOG STATE =====\n"
            + watchdog
            + "\n\n===== END OF PREVIOUS BOOT =====\n"
            + journal
        )
        self.diagnostics.get_buffer().set_text(text)

    def refresh_all(self) -> None:
        self.refresh_status()
        self.refresh_events()
        self.refresh_diagnostics()


if __name__ == "__main__":
    window = CameraControl()
    window.show_all()
    Gtk.main()
