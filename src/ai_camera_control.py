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
gi.require_version("Gdk", "3.0")
from gi.repository import GLib, Gdk, Gtk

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


def event_metadata(path: Path) -> dict:
    for candidate in (path / "event.json", path / "metadata.json"):
        try:
            value = json.loads(candidate.read_text())
            if isinstance(value, dict):
                return value
        except (OSError, json.JSONDecodeError):
            continue
    return {}


def parse_event_datetime(metadata: dict, path: Path) -> datetime:
    for key in ("trigger_at", "finished_at"):
        value = metadata.get(key)

        if not value:
            continue

        try:
            parsed = datetime.fromisoformat(
                str(value).replace("Z", "+00:00")
            )

            if parsed.tzinfo is not None:
                return parsed.astimezone()

            return parsed
        except ValueError:
            continue

    try:
        return datetime.fromtimestamp(path.stat().st_mtime)
    except OSError:
        return datetime.now()


def format_event_time(value: datetime) -> str:
    now = datetime.now()
    event_date = value.date()

    if event_date == now.date():
        prefix = "Today"
        date_text = ""
    elif event_date == now.date().fromordinal(now.date().toordinal() - 1):
        prefix = "Yesterday"
        date_text = ""
    else:
        prefix = ""
        date_text = value.strftime("%b %d, %Y")

    time_text = value.strftime("%I:%M %p").lstrip("0")

    if prefix:
        return f"{prefix} {time_text}"

    return f"{date_text} {time_text}"


def event_duration_seconds(metadata: dict) -> float:
    segments = metadata.get("segments")

    if isinstance(segments, list):
        duration = sum(
            float(segment.get("duration_seconds", 0) or 0)
            for segment in segments
            if isinstance(segment, dict)
        )

        if duration > 0:
            return duration

    try:
        started = datetime.fromisoformat(
            str(metadata.get("trigger_at", "")).replace(
                "Z",
                "+00:00",
            )
        )
        finished = datetime.fromisoformat(
            str(metadata.get("finished_at", "")).replace(
                "Z",
                "+00:00",
            )
        )
        return max(0.0, (finished - started).total_seconds())
    except ValueError:
        return 0.0


def format_duration(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)

    if hours:
        return f"{hours}h {minutes:02d}m"

    if minutes:
        return f"{minutes}m {secs:02d}s"

    return f"{secs}s"


def list_events() -> list[
    tuple[str, str, str, str, str, str, str, str, str]
]:
    rows = []

    for category, root in (
        ("Normal", NORMAL),
        ("Protected", PROTECTED),
    ):
        if not root.exists():
            continue

        for event_path in root.iterdir():
            if not event_path.is_dir():
                continue

            metadata = event_metadata(event_path)
            event_time = parse_event_datetime(
                metadata,
                event_path,
            )

            duration = event_duration_seconds(metadata)

            segment_count = metadata.get("segment_count")
            if segment_count is None:
                try:
                    segment_count = len(
                        list(
                            (event_path / "segments").glob(
                                "*.mkv"
                            )
                        )
                    )
                except OSError:
                    segment_count = 0

            video = metadata.get("video")
            if not isinstance(video, dict):
                video = {}

            width = video.get("width")
            height = video.get("height")
            fps = video.get("fps")
            codec = video.get("codec")

            video_parts = []

            if width and height:
                video_parts.append(f"{width}×{height}")

            if fps:
                video_parts.append(f"{fps} FPS")

            if codec:
                video_parts.append(str(codec))

            video_summary = (
                " · ".join(video_parts)
                if video_parts
                else "Unknown"
            )

            status = str(
                metadata.get(
                    "status",
                    event_status(event_path),
                )
            ).replace("_", " ").title()

            visible_row = (
                format_event_time(event_time),
                format_duration(duration),
                category,
                status,
                format_size(event_size(event_path)),
                str(event_path),
                str(segment_count),
                video_summary,
                str(
                    metadata.get(
                        "event_id",
                        event_path.name,
                    )
                ),
            )

            rows.append(
                (
                    event_time.timestamp(),
                    visible_row,
                )
            )

    rows.sort(key=lambda row: row[0], reverse=True)
    return [row[1] for row in rows]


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
        self.set_default_size(1020, 720)
        self.set_border_width(10)
        self.connect("destroy", Gtk.main_quit)
        self._install_css()

        notebook = Gtk.Notebook()
        self.add(notebook)
        notebook.append_page(self._status_page(), Gtk.Label(label="Status"))
        notebook.append_page(self._events_page(), Gtk.Label(label="Recordings"))
        notebook.append_page(self._diagnostics_page(), Gtk.Label(label="Diagnostics"))

        self.refresh_all()
        GLib.timeout_add_seconds(3, self.refresh_status)

    def _install_css(self) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_data(
            b"""
            .status-page {
                background-color: #f4f6f8;
            }

            .status-header {
                background-color: #263238;
                border-radius: 8px;
            }

            .header-title {
                color: #ffffff;
                font-size: 23px;
                font-weight: bold;
            }

            .header-subtitle {
                color: #cfd8dc;
                font-size: 13px;
            }

            .updated-label {
                color: #b0bec5;
                font-size: 11px;
            }

            .mode-badge {
                color: #ffffff;
                font-weight: bold;
                border-radius: 14px;
                padding: 6px 12px;
            }

            .mode-maintenance {
                background-color: #1565c0;
            }

            .mode-field {
                background-color: #2e7d32;
            }

            .mode-unknown {
                background-color: #616161;
            }

            .status-card {
                background-color: #ffffff;
                border: 1px solid #d6dce1;
                border-radius: 8px;
            }

            .card-title {
                color: #263238;
                font-size: 15px;
                font-weight: bold;
            }

            .status-name {
                color: #5f6b76;
                font-size: 14px;
            }

            .status-value {
                font-size: 14px;
                font-weight: bold;
            }

            .service-primary {
                font-size: 15px;
                font-weight: bold;
            }

            .status-secondary {
                color: #78909c;
                font-size: 11px;
            }

            .status-good {
                color: #2e7d32;
            }

            .status-neutral {
                color: #607d8b;
            }

            .status-warning {
                color: #ef6c00;
            }

            .status-error {
                color: #c62828;
            }

            .readiness-good {
                background-color: #e8f5e9;
                border: 1px solid #a5d6a7;
                border-radius: 8px;
            }

            .readiness-warning {
                background-color: #fff8e1;
                border: 1px solid #ffe082;
                border-radius: 8px;
            }

            .readiness-error {
                background-color: #ffebee;
                border: 1px solid #ef9a9a;
                border-radius: 8px;
            }

            .readiness-title {
                font-size: 15px;
                font-weight: bold;
            }

            .readiness-detail {
                color: #455a64;
            }

            .section-title {
                color: #455a64;
                font-size: 13px;
                font-weight: bold;
            }

            .primary-action {
                background-image: none;
                background-color: #2e7d32;
                color: #ffffff;
                font-weight: bold;
                padding: 9px;
            }

            .field-action {
                background-image: none;
                background-color: #1565c0;
                color: #ffffff;
                font-weight: bold;
                padding: 10px;
            }

            .danger-action {
                background-image: none;
                color: #b71c1c;
                font-weight: bold;
            }

            .destructive-action {
                background-image: none;
                background-color: #c62828;
                color: #ffffff;
                font-weight: bold;
            }

            .recordings-title {
                color: #263238;
                font-size: 20px;
                font-weight: bold;
            }

            .recordings-summary {
                color: #607d8b;
                font-size: 13px;
            }

            .recordings-detail-name {
                color: #607d8b;
                font-size: 13px;
            }

            .recordings-detail-value {
                color: #263238;
                font-size: 13px;
                font-weight: bold;
            }

            .recordings-primary {
                background-image: none;
                background-color: #1565c0;
                color: #ffffff;
                font-weight: bold;
                padding: 8px;
            }

            .recordings-empty {
                color: #78909c;
                font-style: italic;
            }
            """
        )

        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

        self._css_provider = provider

    def _status_page(self):
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(
            Gtk.PolicyType.AUTOMATIC,
            Gtk.PolicyType.AUTOMATIC,
        )

        page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=14,
        )
        page.set_border_width(14)
        page.get_style_context().add_class("status-page")
        scroll.add(page)

        # Header
        header_frame = Gtk.Frame()
        header_frame.set_shadow_type(Gtk.ShadowType.NONE)
        header_frame.get_style_context().add_class("status-header")

        header = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=18,
        )
        header.set_border_width(18)
        header_frame.add(header)
        page.pack_start(header_frame, False, False, 0)

        header_text = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=4,
        )
        header.pack_start(header_text, True, True, 0)

        self.mode_title = Gtk.Label(
            label="AI Camera",
            xalign=0,
        )
        self.mode_title.get_style_context().add_class("header-title")
        header_text.pack_start(self.mode_title, False, False, 0)

        self.mode_subtitle = Gtk.Label(
            label="Checking system state...",
            xalign=0,
        )
        self.mode_subtitle.get_style_context().add_class(
            "header-subtitle"
        )
        header_text.pack_start(self.mode_subtitle, False, False, 0)

        header_status = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
        )
        header_status.set_halign(Gtk.Align.END)
        header.pack_end(header_status, False, False, 0)

        self.mode_badge = Gtk.Label(label="CHECKING MODE")
        self.mode_badge.get_style_context().add_class("mode-badge")
        self.mode_badge.get_style_context().add_class("mode-unknown")
        header_status.pack_start(self.mode_badge, False, False, 0)

        self.updated_label = Gtk.Label(label="Not updated")
        self.updated_label.set_xalign(1)
        self.updated_label.get_style_context().add_class(
            "updated-label"
        )
        header_status.pack_start(
            self.updated_label,
            False,
            False,
            0,
        )

        self.status_labels = {}
        self.status_dots = {}

        def make_card(title, fields):
            frame = Gtk.Frame()
            frame.set_shadow_type(Gtk.ShadowType.NONE)
            frame.set_hexpand(True)
            frame.get_style_context().add_class("status-card")

            content = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL,
                spacing=12,
            )
            content.set_border_width(16)
            frame.add(content)

            heading = Gtk.Label(label=title, xalign=0)
            heading.get_style_context().add_class("card-title")
            content.pack_start(heading, False, False, 0)

            grid = Gtk.Grid(
                column_spacing=12,
                row_spacing=11,
            )
            content.pack_start(grid, False, False, 0)

            for row, (label, key) in enumerate(fields):
                dot = Gtk.Label(label="●")
                dot.set_xalign(0.5)
                dot.get_style_context().add_class(
                    "status-neutral"
                )

                name = Gtk.Label(label=label, xalign=0)
                name.get_style_context().add_class("status-name")

                if key == "camera_service":
                    name.get_style_context().add_class(
                        "service-primary"
                    )

                value = Gtk.Label(
                    label="Checking...",
                    xalign=1,
                )
                value.set_hexpand(True)
                value.set_selectable(True)
                value.get_style_context().add_class(
                    "status-value"
                )
                value.get_style_context().add_class(
                    "status-neutral"
                )

                if key == "camera_service":
                    value.get_style_context().add_class(
                        "service-primary"
                    )

                grid.attach(dot, 0, row, 1, 1)
                grid.attach(name, 1, row, 1, 1)
                grid.attach(value, 2, row, 1, 1)

                self.status_dots[key] = dot
                self.status_labels[key] = value

            if title == "SYSTEM READINESS":
                self.power_raw_label = Gtk.Label(
                    label="Firmware power status: checking...",
                    xalign=0,
                )
                self.power_raw_label.get_style_context().add_class(
                    "status-secondary"
                )
                content.pack_start(
                    self.power_raw_label,
                    False,
                    False,
                    0,
                )

            return frame

        cards = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=14,
        )
        page.pack_start(cards, False, False, 0)

        readiness_card = make_card(
            "SYSTEM READINESS",
            (
                ("Camera", "camera"),
                ("Hailo accelerator", "hailo"),
                ("Recording USB", "usb"),
                ("Free storage", "storage"),
                ("Temperature", "temperature"),
                ("Power", "power"),
            ),
        )
        cards.pack_start(readiness_card, True, True, 0)

        services_card = make_card(
            "SERVICES",
            (
                ("Surveillance", "camera_service"),
                ("Current session", "session"),
                ("Last completed event", "last_event"),
                ("Health logger", "health_service"),
                ("Field watchdog", "watchdog_service"),
                ("Pipeline monitoring", "pipeline"),
            ),
        )
        cards.pack_start(services_card, True, True, 0)

        # Deployment readiness
        self.readiness_frame = Gtk.Frame()
        self.readiness_frame.set_shadow_type(Gtk.ShadowType.NONE)
        self.readiness_frame.get_style_context().add_class(
            "readiness-warning"
        )
        page.pack_start(
            self.readiness_frame,
            False,
            False,
            0,
        )

        readiness_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=16,
        )
        readiness_box.set_border_width(14)
        self.readiness_frame.add(readiness_box)

        readiness_text = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=3,
        )
        readiness_box.pack_start(
            readiness_text,
            True,
            True,
            0,
        )

        self.readiness_title = Gtk.Label(
            label="CHECKING FIELD READINESS",
            xalign=0,
        )
        self.readiness_title.get_style_context().add_class(
            "readiness-title"
        )
        readiness_text.pack_start(
            self.readiness_title,
            False,
            False,
            0,
        )

        self.readiness_detail = Gtk.Label(
            label="Evaluating camera, accelerator, storage, and power.",
            xalign=0,
        )
        self.readiness_detail.set_line_wrap(True)
        self.readiness_detail.get_style_context().add_class(
            "readiness-detail"
        )
        readiness_text.pack_start(
            self.readiness_detail,
            False,
            False,
            0,
        )

        # Surveillance controls
        controls_frame = Gtk.Frame()
        controls_frame.set_shadow_type(Gtk.ShadowType.NONE)
        controls_frame.get_style_context().add_class("status-card")
        page.pack_start(controls_frame, False, False, 0)

        controls_content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
        )
        controls_content.set_border_width(14)
        controls_frame.add(controls_content)

        controls_title = Gtk.Label(
            label="SURVEILLANCE CONTROLS",
            xalign=0,
        )
        controls_title.get_style_context().add_class(
            "section-title"
        )
        controls_content.pack_start(
            controls_title,
            False,
            False,
            0,
        )

        surveillance_buttons = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
        )
        controls_content.pack_start(
            surveillance_buttons,
            False,
            False,
            0,
        )

        self.action_buttons = {}
        surveillance_group = Gtk.SizeGroup(
            mode=Gtk.SizeGroupMode.HORIZONTAL
        )

        for label, action in (
            ("Start Surveillance", "start"),
            ("Stop Surveillance", "stop"),
            ("Restart Surveillance", "restart"),
        ):
            button = Gtk.Button(label=label)
            button.set_size_request(-1, 42)
            button.connect("clicked", self.on_action, action)
            surveillance_group.add_widget(button)
            surveillance_buttons.pack_start(
                button,
                True,
                True,
                0,
            )
            self.action_buttons[action] = button

        self.action_buttons["start"].get_style_context().add_class(
            "primary-action"
        )

        field_button = Gtk.Button(
            label="Prepare for Field Deployment"
        )
        field_button.set_size_request(-1, 46)
        field_button.connect(
            "clicked",
            self.on_action,
            "prepare-field",
        )
        field_button.get_style_context().add_class("field-action")
        controls_content.pack_start(
            field_button,
            False,
            False,
            0,
        )
        self.action_buttons["prepare-field"] = field_button

        # System power controls
        power_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
        )
        page.pack_start(power_row, False, False, 0)

        power_title = Gtk.Label(label="SYSTEM POWER", xalign=0)
        power_title.get_style_context().add_class("section-title")
        power_row.pack_start(power_title, True, True, 0)

        for label, action in (
            ("Reboot", "reboot"),
            ("Shut Down", "poweroff"),
        ):
            button = Gtk.Button(label=label)
            button.set_size_request(130, 36)
            button.connect("clicked", self.on_action, action)
            if action == "poweroff":
                button.get_style_context().add_class(
                    "danger-action"
                )
            power_row.pack_start(button, False, False, 0)
            self.action_buttons[action] = button

        return scroll

    def _events_page(self):
        page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
        )
        page.set_border_width(14)
        page.get_style_context().add_class("status-page")

        # Header
        header = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=16,
        )
        page.pack_start(header, False, False, 0)

        header_text = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=3,
        )
        header.pack_start(header_text, True, True, 0)

        title = Gtk.Label(label="Recordings", xalign=0)
        title.get_style_context().add_class(
            "recordings-title"
        )
        header_text.pack_start(title, False, False, 0)

        self.recordings_count_label = Gtk.Label(
            label="Checking recording library...",
            xalign=0,
        )
        self.recordings_count_label.get_style_context().add_class(
            "recordings-summary"
        )
        header_text.pack_start(
            self.recordings_count_label,
            False,
            False,
            0,
        )

        self.recordings_latest_label = Gtk.Label(
            label="",
            xalign=0,
        )
        self.recordings_latest_label.get_style_context().add_class(
            "recordings-summary"
        )
        header_text.pack_start(
            self.recordings_latest_label,
            False,
            False,
            0,
        )

        refresh = Gtk.Button(label="Refresh")
        refresh.set_size_request(120, 38)
        refresh.connect("clicked", self.refresh_events)
        header.pack_end(refresh, False, False, 0)

        # Recording table
        table_frame = Gtk.Frame()
        table_frame.set_shadow_type(Gtk.ShadowType.NONE)
        table_frame.get_style_context().add_class("status-card")
        page.pack_start(table_frame, True, True, 0)

        table_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=0,
        )
        table_box.set_border_width(1)
        table_frame.add(table_box)

        self.event_store = Gtk.ListStore(
            str,  # Display time
            str,  # Duration
            str,  # Category
            str,  # Status
            str,  # Size
            str,  # Path
            str,  # Segment count
            str,  # Video summary
            str,  # Event ID
        )

        self.event_view = Gtk.TreeView(
            model=self.event_store
        )
        self.event_view.set_headers_visible(True)
        self.event_view.set_enable_search(True)
        self.event_view.set_search_column(0)

        columns = (
            ("Date & Time", 0, 260),
            ("Duration", 1, 110),
            ("Type", 2, 100),
            ("Status", 3, 120),
            ("Size", 4, 100),
        )

        for title_text, index, width in columns:
            renderer = Gtk.CellRendererText()
            renderer.set_property("ypad", 8)

            if index == 3:
                renderer.set_property("weight", 600)

            column = Gtk.TreeViewColumn(
                title_text,
                renderer,
                text=index,
            )
            column.set_resizable(True)
            column.set_min_width(width)

            if index == 0:
                column.set_expand(True)

            self.event_view.append_column(column)

        selection = self.event_view.get_selection()
        selection.set_mode(Gtk.SelectionMode.SINGLE)
        selection.connect(
            "changed",
            self.on_event_selection_changed,
        )

        self.event_view.connect(
            "row-activated",
            self.on_event_row_activated,
        )

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(
            Gtk.PolicyType.AUTOMATIC,
            Gtk.PolicyType.AUTOMATIC,
        )
        scroll.add(self.event_view)
        table_box.pack_start(scroll, True, True, 0)

        # Selected recording information
        detail_frame = Gtk.Frame()
        detail_frame.set_shadow_type(Gtk.ShadowType.NONE)
        detail_frame.get_style_context().add_class(
            "status-card"
        )
        page.pack_start(detail_frame, False, False, 0)

        detail_content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
        )
        detail_content.set_border_width(14)
        detail_frame.add(detail_content)

        detail_title = Gtk.Label(
            label="SELECTED RECORDING",
            xalign=0,
        )
        detail_title.get_style_context().add_class(
            "section-title"
        )
        detail_content.pack_start(
            detail_title,
            False,
            False,
            0,
        )

        detail_grid = Gtk.Grid(
            column_spacing=18,
            row_spacing=8,
        )
        detail_content.pack_start(
            detail_grid,
            False,
            False,
            0,
        )

        self.event_detail_labels = {}

        detail_fields = (
            ("Recorded", "recorded"),
            ("Duration", "duration"),
            ("Segments", "segments"),
            ("Video", "video"),
            ("Type / status", "status"),
            ("Event ID", "event_id"),
        )

        for index, (label_text, key) in enumerate(
            detail_fields
        ):
            row = index % 3
            group = index // 3
            column_offset = group * 2

            name = Gtk.Label(
                label=label_text,
                xalign=0,
            )
            name.get_style_context().add_class(
                "recordings-detail-name"
            )

            value = Gtk.Label(
                label="No recording selected",
                xalign=0,
            )
            value.set_selectable(True)
            value.set_ellipsize(3)
            value.get_style_context().add_class(
                "recordings-detail-value"
            )

            detail_grid.attach(
                name,
                column_offset,
                row,
                1,
                1,
            )
            detail_grid.attach(
                value,
                column_offset + 1,
                row,
                1,
                1,
            )

            self.event_detail_labels[key] = value

        action_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
        )
        detail_content.pack_start(
            action_row,
            False,
            False,
            0,
        )

        self.event_action_buttons = {}

        for label_text, key, callback in (
            (
                "Play Recording",
                "play",
                self.play_selected,
            ),
            (
                "Open Folder",
                "open",
                self.open_selected,
            ),
            (
                "Delete Recording",
                "delete",
                self.delete_selected,
            ),
        ):
            button = Gtk.Button(label=label_text)
            button.set_size_request(170, 40)
            button.set_sensitive(False)
            button.connect("clicked", callback)

            if key == "play":
                button.get_style_context().add_class(
                    "recordings-primary"
                )
            elif key == "delete":
                button.get_style_context().add_class(
                    "danger-action"
                )
                button.get_style_context().add_class(
                    "destructive-action"
                )

            action_row.pack_start(
                button,
                False,
                False,
                0,
            )
            self.event_action_buttons[key] = button

        return page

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

    def on_event_selection_changed(
        self,
        selection,
    ) -> None:
        model, selected = selection.get_selected()

        if selected is None:
            values = {
                "recorded": "No recording selected",
                "duration": "—",
                "segments": "—",
                "video": "—",
                "status": "—",
                "event_id": "—",
            }

            for key, value in values.items():
                self.event_detail_labels[key].set_text(value)

            self.event_action_buttons["play"].set_sensitive(
                False
            )
            self.event_action_buttons["open"].set_sensitive(
                False
            )
            self.event_action_buttons["delete"].set_sensitive(
                False
            )
            return

        values = {
            "recorded": model[selected][0],
            "duration": model[selected][1],
            "segments": model[selected][6],
            "video": model[selected][7],
            "status": (
                f"{model[selected][2]} · "
                f"{model[selected][3]}"
            ),
            "event_id": model[selected][8],
        }

        for key, value in values.items():
            self.event_detail_labels[key].set_text(value)

        event_path = model[selected][5]
        self.event_detail_labels["event_id"].set_tooltip_text(
            event_path
        )

        self.event_action_buttons["play"].set_sensitive(
            True
        )
        self.event_action_buttons["open"].set_sensitive(
            True
        )
        self.event_action_buttons["delete"].set_sensitive(
            True
        )

    def on_event_row_activated(
        self,
        _view,
        _tree_path,
        _column,
    ) -> None:
        self.play_selected(None)

    def selected_event(
        self,
        show_message: bool = True,
    ) -> Path | None:
        model, selected = (
            self.event_view.get_selection().get_selected()
        )

        if selected is None:
            if show_message:
                self.message(
                    "Select a recording first.",
                    Gtk.MessageType.INFO,
                )
            return None

        return Path(model[selected][5])

    def play_selected(self, _button) -> None:
        event_path = self.selected_event()

        if event_path is None:
            return

        playlist_candidates = (
            event_path / "event.m3u",
            event_path / "event.m3u8",
        )

        playlist = next(
            (
                candidate
                for candidate in playlist_candidates
                if candidate.is_file()
            ),
            None,
        )

        if playlist is None:
            segments = sorted(
                (event_path / "segments").glob("*.mkv")
            )

            if not segments:
                self.message(
                    "No MKV segments were found in this recording.",
                    Gtk.MessageType.ERROR,
                )
                return

            playlist = (
                Path(tempfile.gettempdir())
                / "ai-camera-selected-event.m3u"
            )
            playlist.write_text(
                "#EXTM3U\n"
                + "\n".join(
                    str(item)
                    for item in segments
                )
                + "\n"
            )

        vlc = shutil.which("vlc") or shutil.which("cvlc")

        if not vlc:
            self.message(
                "VLC is not installed.",
                Gtk.MessageType.ERROR,
            )
            return

        subprocess.Popen(
            [
                vlc,
                "--avcodec-hw=none",
                "--playlist-autostart",
                str(playlist),
            ]
        )

    def open_selected(self, _button) -> None:
        event_path = self.selected_event()

        if event_path is not None:
            subprocess.Popen(
                ["xdg-open", str(event_path)]
            )

    def delete_selected(self, _button) -> None:
        model, selected = (
            self.event_view.get_selection().get_selected()
        )

        if selected is None:
            self.message(
                "Select a recording first.",
                Gtk.MessageType.INFO,
            )
            return

        event_path = Path(model[selected][5])

        try:
            resolved_path = event_path.resolve()
            allowed_roots = {
                NORMAL.resolve(),
                PROTECTED.resolve(),
            }
        except OSError as exc:
            self.message(
                f"Could not validate the recording path: {exc}",
                Gtk.MessageType.ERROR,
            )
            return

        # Only permit deletion of a direct child of the configured
        # Normal or Protected recording directories.
        if (
            resolved_path.parent not in allowed_roots
            or not resolved_path.is_dir()
        ):
            self.message(
                "Deletion blocked because the selected path is not "
                "a valid recording directory.",
                Gtk.MessageType.ERROR,
            )
            return

        recorded = model[selected][0]
        duration = model[selected][1]
        size = model[selected][4]
        event_id = model[selected][8]

        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.CANCEL,
            text="Delete this recording permanently?",
        )
        dialog.format_secondary_text(
            f"{event_id}\n"
            f"Recorded: {recorded}\n"
            f"Duration: {duration}\n"
            f"Size: {size}\n\n"
            "All video segments, metadata, and the playlist will be "
            "removed. This action cannot be undone."
        )

        dialog.add_button(
            "Delete Permanently",
            Gtk.ResponseType.OK,
        )

        delete_button = dialog.get_widget_for_response(
            Gtk.ResponseType.OK
        )
        if delete_button is not None:
            delete_button.get_style_context().add_class(
                "destructive-action"
            )

        response = dialog.run()
        dialog.destroy()

        if response != Gtk.ResponseType.OK:
            return

        try:
            shutil.rmtree(resolved_path)
        except OSError as exc:
            self.message(
                f"Could not delete the recording:\n{exc}",
                Gtk.MessageType.ERROR,
            )
            return

        self.refresh_events()

        self.message(
            f"Recording deleted:\n{event_id}",
            Gtk.MessageType.INFO,
        )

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
        mode = (
            MODE_FILE.read_text().strip().lower()
            if MODE_FILE.exists()
            else "unknown"
        )

        watchdog = {}
        try:
            watchdog = json.loads(WATCHDOG_FILE.read_text())
        except (OSError, json.JSONDecodeError):
            pass

        camera_service = service_state(
            "ai-camera-parking.service"
        )
        health_service = service_state(
            "ai-camera-health-log.service"
        )
        watchdog_service = service_state(
            "ai-camera-field-watchdog.service"
        )

        camera_connected = Path("/dev/video0").exists()
        hailo_connected = bool(glob.glob("/dev/hailo*"))
        usb_mounted = os.path.ismount(
            "/mnt/ai-camera-usb"
        )

        power_output = command(
            "vcgencmd",
            "get_throttled",
        ).stdout.strip()
        power_raw = (
            power_output.replace("throttled=", "").strip()
            or "unknown"
        )

        try:
            power_flags = int(power_raw, 16)
        except ValueError:
            power_flags = 0

        current_power_flags = power_flags & 0xF
        historical_power_flags = power_flags & 0xF0000

        temp_output = command(
            "vcgencmd",
            "measure_temp",
        ).stdout.strip()
        temperature = (
            temp_output.replace("temp=", "")
            .replace("'C", "°C")
            .strip()
            or "Unavailable"
        )

        free_bytes = None
        try:
            usage = shutil.disk_usage(
                "/mnt/ai-camera-usb"
            )
            free_bytes = usage.free
            storage = format_size(usage.free)
        except OSError:
            storage = "Unavailable"

        newest_session = None
        try:
            sessions = [
                item
                for item in Path(
                    "/dev/shm/ai_camera_buffer"
                ).glob("session_*")
                if item.is_dir()
            ]
            if sessions:
                newest_session = max(
                    sessions,
                    key=lambda item: item.stat().st_mtime,
                )
        except OSError:
            newest_session = None

        latest_event = None
        try:
            completed_events = []

            for event_root in (NORMAL, PROTECTED):
                if not event_root.exists():
                    continue

                for event_path in event_root.iterdir():
                    if (
                        event_path.is_dir()
                        and event_status(event_path)
                        in ("completed", "protected")
                    ):
                        completed_events.append(event_path)

            if completed_events:
                latest_event = max(
                    completed_events,
                    key=lambda item: item.stat().st_mtime,
                )
        except OSError:
            latest_event = None

        tones = (
            "status-good",
            "status-neutral",
            "status-warning",
            "status-error",
        )

        def set_status(key, value, tone):
            label = self.status_labels[key]
            dot = self.status_dots[key]

            label.set_text(value)

            for widget in (label, dot):
                context = widget.get_style_context()
                for class_name in tones:
                    context.remove_class(class_name)
                context.add_class(tone)

        def normal_service(state):
            if state == "active":
                return "Running", "status-good"
            if state == "inactive":
                return "Stopped", "status-neutral"
            if state == "activating":
                return "Starting", "status-warning"
            if state == "deactivating":
                return "Stopping", "status-warning"
            if state == "failed":
                return "Failed", "status-error"
            return state.title(), "status-warning"

        # Header
        badge_context = self.mode_badge.get_style_context()
        for class_name in (
            "mode-maintenance",
            "mode-field",
            "mode-unknown",
        ):
            badge_context.remove_class(class_name)

        if mode == "maintenance":
            self.mode_title.set_text(
                "AI Camera — Maintenance Mode"
            )
            self.mode_subtitle.set_text(
                "Ready for review, diagnostics, and controlled testing"
            )
            self.mode_badge.set_text("MAINTENANCE MODE")
            badge_context.add_class("mode-maintenance")
        elif mode == "field":
            self.mode_title.set_text(
                "AI Camera — Field Mode"
            )
            self.mode_subtitle.set_text(
                "Unattended surveillance is expected to be running"
            )
            self.mode_badge.set_text("FIELD MODE")
            badge_context.add_class("mode-field")
        else:
            self.mode_title.set_text(
                "AI Camera — Mode Unknown"
            )
            self.mode_subtitle.set_text(
                "The boot-mode selector has not reported a mode"
            )
            self.mode_badge.set_text("MODE UNKNOWN")
            badge_context.add_class("mode-unknown")

        updated = datetime.now().strftime("%I:%M:%S %p")
        self.updated_label.set_text(
            f"Updated {updated.lstrip('0')}"
        )

        # Hardware and storage
        set_status(
            "camera",
            "Connected" if camera_connected else "Missing",
            "status-good" if camera_connected else "status-error",
        )
        set_status(
            "hailo",
            "Connected" if hailo_connected else "Missing",
            "status-good" if hailo_connected else "status-error",
        )
        set_status(
            "usb",
            "Mounted" if usb_mounted else "Missing",
            "status-good" if usb_mounted else "status-error",
        )

        if free_bytes is None:
            storage_tone = "status-error"
        elif free_bytes < 1024 ** 3:
            storage_tone = "status-error"
        elif free_bytes < 5 * 1024 ** 3:
            storage_tone = "status-warning"
        else:
            storage_tone = "status-good"

        set_status("storage", storage, storage_tone)

        try:
            temp_value = float(
                temperature.replace("°C", "")
            )
        except ValueError:
            temp_value = None

        if temp_value is None:
            temperature_tone = "status-warning"
        elif temp_value >= 80:
            temperature_tone = "status-error"
        elif temp_value >= 70:
            temperature_tone = "status-warning"
        else:
            temperature_tone = "status-good"

        set_status(
            "temperature",
            temperature,
            temperature_tone,
        )

        if current_power_flags:
            power_conditions = []
            if current_power_flags & 0x1:
                power_conditions.append("undervoltage")
            if current_power_flags & 0x2:
                power_conditions.append("frequency capped")
            if current_power_flags & 0x4:
                power_conditions.append("throttling")
            if current_power_flags & 0x8:
                power_conditions.append("temperature limit")

            power_text = "Active: " + ", ".join(
                power_conditions
            )
            power_tone = "status-error"
        elif historical_power_flags:
            power_text = "Healthy now · previous warning"
            power_tone = "status-warning"
        else:
            power_text = "Healthy"
            power_tone = "status-good"

        set_status("power", power_text, power_tone)
        self.status_labels["power"].set_tooltip_text(
            f"Firmware throttling value: {power_raw}"
        )
        self.power_raw_label.set_text(
            f"Firmware power status: {power_raw}"
        )

        # Services
        camera_text, camera_tone = normal_service(
            camera_service
        )
        health_text, health_tone = normal_service(
            health_service
        )

        if mode == "field":
            if camera_service != "active":
                camera_tone = "status-error"
            if health_service != "active":
                health_tone = "status-error"

        set_status(
            "camera_service",
            camera_text,
            camera_tone,
        )

        if camera_service == "active":
            if newest_session is None:
                session_text = "Starting recording"
                session_tone = "status-warning"
            else:
                try:
                    session_parts = newest_session.name.split("_")
                    session_started = datetime.strptime(
                        "_".join(session_parts[1:3]),
                        "%Y%m%d_%H%M%S",
                    )
                    session_text = session_started.strftime(
                        "Started %I:%M:%S %p"
                    ).replace(" 0", " ")
                except (ValueError, IndexError):
                    session_text = "Recording"
                session_tone = "status-good"
        else:
            session_text = "Not recording"
            session_tone = "status-neutral"

        set_status(
            "session",
            session_text,
            session_tone,
        )

        if latest_event is None:
            last_event_text = "None recorded"
            last_event_tone = "status-neutral"
            self.status_labels["last_event"].set_tooltip_text(
                None
            )
        else:
            try:
                event_time = datetime.fromtimestamp(
                    latest_event.stat().st_mtime
                )

                if event_time.date() == datetime.now().date():
                    last_event_text = event_time.strftime(
                        "Today %I:%M %p"
                    ).replace(" 0", " ")
                else:
                    last_event_text = event_time.strftime(
                        "%b %d, %I:%M %p"
                    ).replace(" 0", " ")
            except OSError:
                last_event_text = latest_event.name

            last_event_tone = "status-good"
            self.status_labels["last_event"].set_tooltip_text(
                str(latest_event)
            )

        set_status(
            "last_event",
            last_event_text,
            last_event_tone,
        )

        set_status(
            "health_service",
            health_text,
            health_tone,
        )

        if mode == "maintenance":
            watchdog_text = "Not required"
            watchdog_tone = "status-neutral"
        else:
            watchdog_text, watchdog_tone = normal_service(
                watchdog_service
            )
            if (
                mode == "field"
                and watchdog_service != "active"
            ):
                watchdog_tone = "status-error"

        set_status(
            "watchdog_service",
            watchdog_text,
            watchdog_tone,
        )

        if mode == "maintenance":
            pipeline_text = "Not monitored"
            pipeline_tone = "status-neutral"
        else:
            pipeline_value = str(
                watchdog.get("pipeline", "unknown")
            )
            lowered = pipeline_value.lower()

            if lowered in (
                "healthy",
                "active",
                "running",
                "ok",
            ):
                pipeline_text = "Healthy"
                pipeline_tone = "status-good"
            elif lowered in ("unknown", ""):
                pipeline_text = "Waiting for watchdog"
                pipeline_tone = "status-warning"
            else:
                pipeline_text = pipeline_value.replace(
                    "_",
                    " ",
                ).title()
                pipeline_tone = "status-warning"

        set_status(
            "pipeline",
            pipeline_text,
            pipeline_tone,
        )

        # Deployment readiness
        readiness_issues = []

        if not camera_connected:
            readiness_issues.append("camera is missing")
        if not hailo_connected:
            readiness_issues.append(
                "Hailo accelerator is missing"
            )
        if not usb_mounted:
            readiness_issues.append(
                "recording USB is not mounted"
            )
        elif free_bytes is not None and free_bytes < 1024 ** 3:
            readiness_issues.append(
                "less than 1 GB of storage remains"
            )
        if current_power_flags:
            readiness_issues.append(
                "a power or throttling warning is active"
            )

        readiness_context = (
            self.readiness_frame.get_style_context()
        )
        for class_name in (
            "readiness-good",
            "readiness-warning",
            "readiness-error",
        ):
            readiness_context.remove_class(class_name)

        ready_for_field = not readiness_issues

        if ready_for_field:
            self.readiness_title.set_text(
                "READY FOR FIELD DEPLOYMENT"
            )
            self.readiness_detail.set_text(
                "Camera, Hailo, recording storage, and current "
                "power checks passed."
            )
            readiness_context.add_class("readiness-good")
        else:
            self.readiness_title.set_text(
                "ATTENTION REQUIRED"
            )
            self.readiness_detail.set_text(
                "Not ready: " + "; ".join(readiness_issues) + "."
            )
            readiness_context.add_class("readiness-error")

        # Context-aware buttons
        camera_busy = camera_service in (
            "activating",
            "deactivating",
        )
        camera_running = camera_service == "active"

        self.action_buttons["start"].set_sensitive(
            not camera_running and not camera_busy
        )
        self.action_buttons["stop"].set_sensitive(
            camera_running or camera_service == "activating"
        )
        self.action_buttons["restart"].set_sensitive(
            camera_running and not camera_busy
        )
        self.action_buttons["prepare-field"].set_sensitive(
            ready_for_field
            and mode == "maintenance"
            and not camera_busy
        )

        return True

    def refresh_events(self, _button=None) -> None:
        selected_path = None
        selection = self.event_view.get_selection()
        model, selected = selection.get_selected()

        if selected is not None:
            selected_path = model[selected][5]

        rows = list_events()
        self.event_store.clear()

        total_size = 0

        for row in rows:
            self.event_store.append(row)
            total_size += event_size(Path(row[5]))

        count = len(rows)
        noun = "recording" if count == 1 else "recordings"

        self.recordings_count_label.set_text(
            f"{count} {noun} · {format_size(total_size)} used"
        )

        if rows:
            self.recordings_latest_label.set_text(
                f"Latest recording: {rows[0][0]}"
            )
        else:
            self.recordings_latest_label.set_text(
                "No completed recordings found."
            )

        selected_iter = None
        iterator = self.event_store.get_iter_first()

        while iterator is not None:
            if (
                selected_path is not None
                and self.event_store[iterator][5]
                == selected_path
            ):
                selected_iter = iterator
                break

            iterator = self.event_store.iter_next(iterator)

        if selected_iter is None:
            selected_iter = self.event_store.get_iter_first()

        if selected_iter is not None:
            selection.select_iter(selected_iter)
            self.event_view.scroll_to_cell(
                self.event_store.get_path(selected_iter),
                None,
                False,
                0,
                0,
            )
        else:
            selection.unselect_all()
            self.on_event_selection_changed(selection)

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
