APP_VERSION = "3.4.0"
DIRECT_COPY_FORMAT = "Copie directe (sans perte)"
EXPORT_FORMATS = ("mp3", "flac", "m4a", "opus", DIRECT_COPY_FORMAT)
COVER_COMPATIBLE_FORMATS = ("mp3", "m4a", "mp4", "flac")
BROWSER_COOKIE_CHOICES = (
    "Accès public (par défaut)",
    "Session Firefox (compte/privé)",
    "Session Chrome (compte/privé)",
    "Session Chromium (compte/privé)",
    "Session Brave (compte/privé)",
)


class VideoDownloadError(RuntimeError):
    pass


MASTERING_PRESETS = (
    "Mastering : Original",
    "Mastering : Clarté Live",
    "Mastering : Dynamique Radio",
    "Mastering : Immersion Live",
)
MASTERING_PRESET_FILTERS = {
    MASTERING_PRESETS[0]: None,
    MASTERING_PRESETS[1]: "highpass=f=90,equalizer=f=250:t=q:w=1.2:g=-2.5,treble=g=3.8:f=3500",
    MASTERING_PRESETS[2]: "highpass=f=65,bass=g=2.8:f=95,acompressor=threshold=-19dB:ratio=3:attack=15:release=180:makeup=2.5,alimiter=limit=0.95",
    MASTERING_PRESETS[3]: "highpass=f=55,bass=g=2.5:f=95,treble=g=3.5:f=3500,extrastereo=m=1.45,acompressor=threshold=-20dB:ratio=2.2:attack=20:release=200:makeup=2.0,alimiter=limit=0.95",
}

import array
import base64
import binascii
import cairo
import atexit
import datetime
import html
import json
import logging
import math
import os
import platform
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from html.parser import HTMLParser

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

EMBEDDED_MANIFEST_RE = re.compile(
    r"""(?P<url>(?:(?:https?:)?//[^\s"'<>\\]*|(?:\.\.?/|/)?[A-Za-z0-9_~%.-][A-Za-z0-9_~%./+-]*)\.(?:m3u8|mpd)(?:\?[^\s"'<>\\]*)?)""",
    re.IGNORECASE,
)


class _EmbeddedPageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.og_title = None
        self._title_parts = []
        self._inside_title = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attributes = dict(attrs)
        if tag == "meta":
            property_name = (
                attributes.get("property") or attributes.get("name") or ""
            ).lower()
            if property_name == "og:title":
                self.og_title = attributes.get("content", "").strip() or None
        elif tag == "title":
            self._inside_title = True

    def handle_endtag(self, tag):
        if tag.lower() == "title":
            self._inside_title = False

    def handle_data(self, data):
        if self._inside_title:
            self._title_parts.append(data)

    def get_title(self):
        return self.og_title or " ".join(
            "".join(self._title_parts).split()
        ) or None


class _SetlistFmDocumentParser(HTMLParser):
    _VOID_TAGS = {
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = {"tag": "document", "attrs": {}, "children": []}
        self._stack = [self.root]

    def handle_starttag(self, tag, attrs):
        self._append_node(tag, attrs, push=tag.lower() not in self._VOID_TAGS)

    def handle_startendtag(self, tag, attrs):
        self._append_node(tag, attrs, push=False)

    def _append_node(self, tag, attrs, push):
        node = {
            "tag": tag.lower(),
            "attrs": dict(attrs),
            "children": [],
        }
        self._stack[-1]["children"].append(node)
        if push:
            self._stack.append(node)

    def handle_endtag(self, tag):
        tag = tag.lower()
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index]["tag"] == tag:
                del self._stack[index:]
                return

    def handle_data(self, data):
        self._stack[-1]["children"].append(data)

    def iter_nodes(self, node=None, ancestors=()):
        node = self.root if node is None else node
        for child in node["children"]:
            if isinstance(child, dict):
                yield child, ancestors
                yield from self.iter_nodes(child, ancestors + (child,))

    def node_text(self, node, ignored_classes=()):
        attrs = node.get("attrs", {})
        classes = {name.lower() for name in attrs.get("class", "").split()}
        if classes.intersection(ignored_classes):
            return ""
        return " ".join(
            child
            if isinstance(child, str)
            else self.node_text(child, ignored_classes)
            for child in node["children"]
        )


CUSTOM_CSS = b"""
.sidebar {
    background-color: alpha(@theme_fg_color, 0.04);
    border-right: 1px solid alpha(@theme_fg_color, 0.12);
}
.section-title {
    font-weight: bold;
    font-size: 11px;
    opacity: 0.7;
    letter-spacing: 0.5px;
}
.cover-frame {
    border: 1px solid alpha(@theme_fg_color, 0.18);
    border-radius: 8px;
    background-color: alpha(@theme_fg_color, 0.05);
}
.pill-btn {
    border-radius: 6px;
}
.shortcuts-hint {
    font-size: 11px;
}
"""

GLib.set_prgname("concertsplitter")


class ConcertSplitterWindow(Gtk.Window):
    def __init__(self):
        super().__init__(title=f"ConcertSplitter v{APP_VERSION}")
        self.set_size_request(1060, -1)
        default_height = 690
        try:
            display = Gdk.Display.get_default()
            monitor = display.get_primary_monitor() if display is not None else None
            workarea = monitor.get_workarea() if monitor is not None else None
            if workarea is not None and workarea.height > 24:
                default_height = min(760, workarea.height - 24)
        except (AttributeError, GLib.Error, TypeError):
            logging.debug("Impossible de détecter la zone de travail de l'écran.")
        self.set_default_size(1040, default_height)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.connect("key-press-event", self.on_window_key_press)

        # Chargement de la feuille de style CSS moderne
        css_provider = Gtk.CssProvider()
        css_provider.load_from_data(CUSTOM_CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(),
            css_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

        # Barre d'en-tête unifiée style macOS
        header = Gtk.HeaderBar()
        self.header_bar = header
        header.set_show_close_button(True)
        header.props.title = f"ConcertSplitter v{APP_VERSION}"
        header.props.subtitle = "Studio de découpage et d'extraction de concerts"

        self.btn_add_desktop_entry = Gtk.Button.new_from_icon_name(
            "view-pin-symbolic", Gtk.IconSize.BUTTON
        )
        self.btn_add_desktop_entry.set_label("Menu")
        self.btn_add_desktop_entry.set_always_show_image(True)
        self.btn_add_desktop_entry.set_tooltip_text(
            "Ajouter ou mettre à jour le raccourci dans le menu des applications Linux"
        )
        self.btn_add_desktop_entry.set_relief(Gtk.ReliefStyle.NONE)
        self.btn_add_desktop_entry.connect(
            "clicked", self.on_add_desktop_entry_clicked
        )

        self.btn_app_menu = Gtk.MenuButton()
        self.btn_app_menu.set_relief(Gtk.ReliefStyle.NONE)
        self.btn_app_menu.set_tooltip_text(
            "Menu de ConcertSplitter (Ctrl+?)"
        )
        self.btn_app_menu.set_image(
            Gtk.Image.new_from_icon_name(
                "open-menu-symbolic", Gtk.IconSize.BUTTON
            )
        )
        self.app_menu_popover = Gtk.Popover.new(self.btn_app_menu)
        self.btn_app_menu.set_popover(self.app_menu_popover)
        self.app_menu_popover.set_position(Gtk.PositionType.BOTTOM)
        app_menu_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=3, margin=6
        )
        for label, callback in (
            ("🔄 Mettre à jour le moteur vidéo", self.on_update_ytdlp_clicked),
            ("Raccourcis clavier  Ctrl+?", self.on_show_shortcuts_clicked),
            ("Dépôt GitHub", self.on_open_repository_clicked),
            ("À propos de ConcertSplitter", self.on_about_clicked),
        ):
            menu_action = Gtk.ModelButton(text=label)
            menu_action.connect(
                "clicked", self._run_header_menu_action, callback
            )
            app_menu_box.pack_start(menu_action, False, False, 0)
        self.app_menu_popover.add(app_menu_box)
        app_menu_box.show_all()

        self.set_titlebar(header)
        settings = Gtk.Settings.get_default()
        if settings is not None:
            settings.connect(
                "notify::gtk-decoration-layout",
                self._on_decoration_layout_changed,
            )
        self._position_desktop_button()

        base_dir = os.path.dirname(os.path.abspath(__file__))
        for icon_candidate in [
            os.path.join(base_dir, "concertsplitter.png"),
            os.path.join(os.environ.get("APPDIR", ""), "concertsplitter.png"),
            "concertsplitter.png",
        ]:
            if os.path.isfile(icon_candidate):
                self.set_icon_from_file(icon_candidate)
                break

        self.app_data_dir = os.path.join(os.path.expanduser("~"), ".local", "share", "concert_splitter")
        os.makedirs(self.app_data_dir, exist_ok=True)

        ext = ".exe" if platform.system() == "Windows" else ""
        self.local_ytdlp = os.path.join(self.app_data_dir, f"yt-dlp{ext}")
        self.local_ffmpeg = os.path.join(self.app_data_dir, f"ffmpeg{ext}")
        self.local_ffprobe = os.path.join(self.app_data_dir, f"ffprobe{ext}")

        self.temp_dir = tempfile.mkdtemp(prefix="concert_dl_")
        atexit.register(self.cleanup_temp)
        self.cached_url = None
        self.cached_downloaded_file = None
        self.cached_video_info = None
        self._restoring_project_data = False
        self._last_analyzed_source = None
        self._autosave_session_restored = False
        self.default_year = ""
        self._autosave_path = os.path.join(
            os.path.expanduser("~"),
            ".cache",
            "concertsplitter",
            "autosave.csplit.json",
        )
        self._autosave_timeout_id = None
        self._autosave_generation = 0
        self._autosave_state_lock = threading.Lock()
        self._autosave_write_lock = threading.Lock()
        self._autosave_suspended = False
        self._autosave_dirty = False
        self._autosave_clear_requested = False
        self._extraction_succeeded = False
        self._closing = False
        self._cover_base64_cache_key = None
        self._cover_base64_cache = None
        self._cover_base64_cache_lock = threading.Lock()
        self._metadata_autofill_generation = 0
        self._year_manually_modified = False
        self._setting_year_programmatically = False
        self.current_target_file = None
        self.current_cover_path = None
        self.web_cover_candidates = []
        self.cover_crop_offset = 0.0
        self.cover_crop_offset_y = 0.0
        self.cover_zoom = 1.0
        self._cover_canvas_pixbufs = {}
        self._cover_canvas_drag = {}
        self._cover_canvas_crop_states = {}
        self.current_project_path = None
        self.last_output_folder = None
        self.total_duration = 0.0
        self.detected_segments = []
        self.markers = []
        self._last_added_marker = None
        self.undo_stack = []
        self.waveform_peaks = []
        self.last_wave_click_time = None
        self.hover_snap_time = None
        self.selected_track_idx = -1
        self.wave_zoom = 1.0
        self.wave_offset = 0.0
        self.wave_zoom_mode = False
        self.dragging_edge = None
        self.hover_edge = None
        self.preview_process = None
        self.preview_ffmpeg_process = None
        self.playback_position = None
        self.playback_timer_id = None
        self.playback_timer_generation = None
        self.playback_started_at = None
        self.playback_start_position = None
        self.playback_end_position = None
        self.active_preview_mode = None
        self.active_process = None
        self.cancel_requested = False
        self.preview_temp_file = None
        self.preview_lock = threading.Lock()
        self.preview_generation = 0
        self.pulse_timer_id = None
        self._status_message_generation = 0

        self.build_ui()

    def cleanup_temp(self):
        self.stop_audio_preview()
        if self.temp_dir and os.path.exists(self.temp_dir) and (
            self._extraction_succeeded or not os.path.isfile(self._autosave_path)
        ):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _build_project_data(self):
        if not self.current_target_file:
            return None
        return {
            "format_version": 1,
            "source_file": os.path.abspath(self.current_target_file),
            "source_mode": (
                "url" if self.source_stack.get_visible_child_name() == "url" else "local"
            ),
            "source_url": self.entry_url.get_text().strip(),
            "browser_cookies": (
                self.combo_cookies.get_active_text()
                or BROWSER_COOKIE_CHOICES[0]
            ),
            "output_dir": self.entry_out.get_text(),
            "metadata": {
                "artist": self.entry_artist.get_text(),
                "album": self.entry_album.get_text(),
                "year": self.entry_year.get_text(),
                "export_format": self.combo_fmt.get_active_text(),
                "fade": self.chk_fade.get_active(),
                "normalize": self.chk_norm.get_active(),
                "trim_silence": self.chk_trim_silence.get_active(),
                "mastering_preset": self.combo_mastering.get_active_text(),
            },
            "cover_path": self.current_cover_path,
            "cover_crop_offset": self.cover_crop_offset,
            "cover_crop_offset_y": self.cover_crop_offset_y,
            "cover_zoom": self.cover_zoom,
            "segments": [
                {"start": start, "end": end, "title": title, "enabled": enabled}
                for start, end, title, enabled in self.detected_segments
            ],
            "markers": list(self.markers),
        }

    def _add_cover_data(self, project):
        cover_path = project.get("cover_path")
        if not cover_path or not os.path.isfile(cover_path):
            return
        cover_stat = os.stat(cover_path)
        cache_key = (
            os.path.abspath(cover_path),
            cover_stat.st_mtime_ns,
            cover_stat.st_size,
        )
        with self._cover_base64_cache_lock:
            if cache_key != self._cover_base64_cache_key:
                with open(cover_path, "rb") as cover_file:
                    self._cover_base64_cache = base64.b64encode(
                        cover_file.read()
                    ).decode("ascii")
                self._cover_base64_cache_key = cache_key
            project["cover_base64"] = self._cover_base64_cache

    def _schedule_autosave(self, *_args):
        if self._autosave_suspended or self._closing or not self.current_target_file:
            return
        if not self.detected_segments:
            return
        self._autosave_dirty = True
        self._autosave_clear_requested = False
        self._extraction_succeeded = False
        if self._autosave_timeout_id is not None:
            GLib.source_remove(self._autosave_timeout_id)
        with self._autosave_state_lock:
            self._autosave_generation += 1
            generation = self._autosave_generation
        self._autosave_timeout_id = GLib.timeout_add(
            1000, self._start_autosave, generation
        )

    def _on_cookie_choice_changed(self, *_args):
        style_context = self.btn_cookies.get_style_context()
        if self.combo_cookies.get_active() == 0:
            style_context.remove_class("suggested-action")
        else:
            style_context.add_class("suggested-action")
        self._schedule_autosave()

    def _start_autosave(self, generation):
        self._autosave_timeout_id = None
        with self._autosave_state_lock:
            if generation != self._autosave_generation:
                return False
        if (
            self._autosave_suspended
            or self._closing
            or not self.current_target_file
            or not self.detected_segments
        ):
            return False
        project = self._build_project_data()
        if project is not None:
            threading.Thread(
                target=self._write_autosave_snapshot,
                args=(project, generation),
                daemon=True,
            ).start()
        return False

    def _write_autosave_snapshot(self, project, generation):
        temp_path = None
        with self._autosave_write_lock:
            with self._autosave_state_lock:
                if generation != self._autosave_generation:
                    return
            try:
                self._add_cover_data(project)
                project_dir = os.path.dirname(self._autosave_path)
                os.makedirs(project_dir, exist_ok=True)
                fd, temp_path = tempfile.mkstemp(
                    prefix=".autosave-", suffix=".tmp", dir=project_dir
                )
                with os.fdopen(fd, "w", encoding="utf-8") as project_file:
                    json.dump(project, project_file, ensure_ascii=False, indent=2)
                    project_file.write("\n")
                os.replace(temp_path, self._autosave_path)
            except (OSError, TypeError, ValueError):
                if temp_path and os.path.exists(temp_path):
                    try:
                        os.remove(temp_path)
                    except OSError:
                        logging.exception("Could not remove incomplete autosave file")
                logging.exception("Could not write automatic project backup")

    def _cancel_autosave_timeout(self):
        if self._autosave_timeout_id is not None:
            GLib.source_remove(self._autosave_timeout_id)
            self._autosave_timeout_id = None
        return False

    def _remove_autosave_file(self, generation):
        try:
            with self._autosave_write_lock:
                with self._autosave_state_lock:
                    if generation != self._autosave_generation:
                        return
                try:
                    os.remove(self._autosave_path)
                except FileNotFoundError:
                    pass
                except OSError:
                    logging.exception("Could not remove automatic project backup")
        finally:
            self._cleanup_stale_temp_dirs()

    def _clear_autosave_file(self, wait=False):
        self._autosave_dirty = False
        self._autosave_clear_requested = True
        with self._autosave_state_lock:
            self._autosave_generation += 1
            generation = self._autosave_generation
        if wait:
            self._cancel_autosave_timeout()
            self._remove_autosave_file(generation)
        else:
            GLib.idle_add(self._cancel_autosave_timeout)
            threading.Thread(
                target=self._remove_autosave_file,
                args=(generation,),
                daemon=True,
            ).start()
        self._cleanup_stale_temp_dirs()

    def _cleanup_stale_temp_dirs(self):
        protected_dirs = {
            os.path.normcase(os.path.abspath(self.temp_dir)),
        }
        source_files = [self.current_target_file]
        if os.path.isfile(self._autosave_path):
            try:
                with open(self._autosave_path, "r", encoding="utf-8") as autosave_file:
                    autosave_project = json.load(autosave_file)
            except FileNotFoundError:
                pass
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                logging.exception(
                    "Could not read automatic project backup for temporary directory cleanup"
                )
            else:
                if isinstance(autosave_project, dict):
                    source_files.append(autosave_project.get("source_file"))

        for source_file in source_files:
            if isinstance(source_file, str) and source_file:
                source_dir = os.path.normcase(
                    os.path.abspath(os.path.dirname(source_file))
                )
                protected_dirs.add(source_dir)

        temp_root = os.path.abspath(tempfile.gettempdir())
        try:
            temp_dirs = os.scandir(temp_root)
        except OSError:
            logging.exception("Could not scan temporary directory")
            return

        with temp_dirs:
            for entry in temp_dirs:
                if not entry.name.startswith("concert_dl_"):
                    continue
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    logging.exception("Could not inspect temporary directory %s", entry.path)
                    continue

                candidate = os.path.normcase(os.path.abspath(entry.path))
                is_protected = False
                for protected_dir in protected_dirs:
                    try:
                        if os.path.commonpath((candidate, protected_dir)) == candidate:
                            is_protected = True
                            break
                    except ValueError:
                        continue
                if not is_protected:
                    shutil.rmtree(entry.path, ignore_errors=True)

    def _restore_autosave_if_available(self):
        if os.path.isfile(self._autosave_path):
            threading.Thread(
                target=self._validate_autosave_for_restore,
                daemon=True,
            ).start()
        self._cleanup_stale_temp_dirs()
        return False

    def _validate_autosave_for_restore(self):
        try:
            with open(self._autosave_path, "r", encoding="utf-8") as autosave_file:
                project = self._validate_project(
                    json.load(autosave_file), self._autosave_path
                )
            if not os.path.isfile(project["source_file"]) and not project["source_url"]:
                raise ValueError("The autosave source file is no longer available.")
            if not project["segments"]:
                raise ValueError("The automatic project backup contains no tracks.")
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
            logging.exception("Discarding invalid automatic project backup")
            self._clear_autosave_file()
            return
        GLib.idle_add(self._show_autosave_restore_dialog)

    def _show_autosave_restore_dialog(self):
        if self._closing or not os.path.isfile(self._autosave_path):
            return False
        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=0,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO,
            text="Une session interrompue a été retrouvée.",
        )
        dialog.format_secondary_text(
            "Souhaitez-vous restaurer la dernière sauvegarde automatique ?"
        )
        dialog.set_modal(False)
        dialog.set_default_response(Gtk.ResponseType.YES)
        dialog.connect("response", self._on_autosave_restore_response)
        self._autosave_restore_dialog = dialog
        dialog.show_all()
        return False

    def _on_autosave_restore_response(self, dialog, response):
        dialog.destroy()
        self._autosave_restore_dialog = None
        if response == Gtk.ResponseType.YES:
            self.open_project_from_path(
                self._autosave_path,
                allow_source_redownload=True,
            )
        else:
            self._clear_autosave_file()

    def on_window_destroy(self, *_args):
        self._closing = True
        self._cancel_autosave_timeout()
        if self._extraction_succeeded or self._autosave_clear_requested:
            self._clear_autosave_file(wait=True)
        elif self._autosave_dirty:
            project = self._build_project_data()
            if project is not None:
                with self._autosave_state_lock:
                    generation = self._autosave_generation
                self._write_autosave_snapshot(project, generation)
        if self.temp_dir and os.path.exists(self.temp_dir) and (
            self._extraction_succeeded or not os.path.isfile(self._autosave_path)
        ):
            shutil.rmtree(self.temp_dir, ignore_errors=True)
        Gtk.main_quit()

    def _make_section_label(self, text):
        lbl = Gtk.Label(label=text.upper(), xalign=0)
        lbl.get_style_context().add_class("section-title")
        return lbl

    def _terminate_process_group(self, proc):
        if proc is None or proc.poll() is not None:
            return
        try:
            if platform.system() == "Windows":
                proc.terminate()
            else:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (OSError, ProcessLookupError):
            try:
                proc.terminate()
            except OSError:
                return
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            try:
                if platform.system() == "Windows":
                    proc.kill()
                else:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (OSError, ProcessLookupError):
                try:
                    proc.kill()
                except OSError:
                    pass

    def build_ui(self):
        # Conteneur principal scindé : Panneau gauche (Réglages) | Panneau droit (Analyse & Pistes)
        paned = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.add(paned)

        # =====================================================================
        # COLONNE GAUCHE : SIDEBAR RÉGLAGES (345 px)
        # =====================================================================
        sidebar_scroll = Gtk.ScrolledWindow()
        sidebar_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.NEVER)
        sidebar_scroll.set_size_request(345, -1)
        sidebar_scroll.get_style_context().add_class("sidebar")
        paned.pack_start(sidebar_scroll, False, False, 0)

        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin=10)
        sidebar_scroll.add(sidebar)

        project_buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sidebar.pack_start(project_buttons, False, False, 0)

        self.btn_open_project = Gtk.Button.new_from_icon_name("document-open-symbolic", Gtk.IconSize.BUTTON)
        self.btn_open_project.set_label("Ouvrir projet")
        self.btn_open_project.set_always_show_image(True)
        self.btn_open_project.set_tooltip_text("Ouvrir une session de travail (.csplit.json).")
        self.btn_open_project.connect("clicked", self.on_open_project_clicked)
        project_buttons.pack_start(self.btn_open_project, True, True, 0)

        self.btn_save_project = Gtk.Button.new_from_icon_name("document-save-symbolic", Gtk.IconSize.BUTTON)
        self.btn_save_project.set_label("Enregistrer")
        self.btn_save_project.set_always_show_image(True)
        self.btn_save_project.set_tooltip_text("Enregistrer la session de travail (Ctrl+S).")
        self.btn_save_project.connect("clicked", self.on_save_project_clicked)
        project_buttons.pack_start(self.btn_save_project, True, True, 0)

        # --- 1. SOURCE ---
        sidebar.pack_start(self._make_section_label("1. Source du concert"), False, False, 0)

        self.source_stack = Gtk.Stack()
        self.source_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.source_stack.set_transition_duration(150)

        # Onglet URL
        box_url = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.entry_url = Gtk.Entry()
        self.entry_url.set_placeholder_text("https://arte.tv...")
        box_url.pack_start(self.entry_url, True, True, 0)
        self.btn_cookies = Gtk.MenuButton()
        self.btn_cookies.set_image(Gtk.Image.new_from_icon_name("dialog-password-symbolic", Gtk.IconSize.BUTTON))
        self.btn_cookies.set_tooltip_text(
            "Concert privé ou limite d'âge ? Choisir la session d'un navigateur"
        )
        self.cookie_popover = Gtk.Popover.new(self.btn_cookies)
        self.btn_cookies.set_popover(self.cookie_popover)
        cookie_popover_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=10
        )
        cookie_help = Gtk.Label(
            label="Concert privé ou limite d'âge ?\n"
            "Utiliser la session connectée de :"
        )
        cookie_help.set_xalign(0)
        cookie_help.set_line_wrap(True)
        cookie_popover_box.pack_start(cookie_help, False, False, 0)
        self.combo_cookies = Gtk.ComboBoxText()
        self.combo_cookies.set_name("combo_cookies")
        for choice in BROWSER_COOKIE_CHOICES:
            self.combo_cookies.append_text(choice)
        self.combo_cookies.set_active(0)
        self.combo_cookies.connect("changed", self._on_cookie_choice_changed)
        cookie_popover_box.pack_start(self.combo_cookies, False, False, 0)
        self.cookie_popover.add(cookie_popover_box)
        cookie_popover_box.show_all()
        box_url.pack_start(self.btn_cookies, False, False, 0)
        self.source_stack.add_titled(box_url, "url", "URL Web")

        # Onglet Fichier local
        box_file = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box_file.set_valign(Gtk.Align.START)
        self.entry_file = Gtk.Entry()
        self.entry_file.set_placeholder_text("Vidéo ou fichier audio...")
        box_file.pack_start(self.entry_file, True, True, 0)
        btn_browse_in = Gtk.Button(label="...")
        btn_browse_in.set_tooltip_text("Parcourir les fichiers")
        btn_browse_in.connect("clicked", self.on_browse_input)
        box_file.pack_start(btn_browse_in, False, False, 0)
        self.source_stack.add_titled(box_file, "file", "Fichier local")

        source_switcher = Gtk.StackSwitcher()
        source_switcher.set_stack(self.source_stack)
        source_switcher.set_homogeneous(True)
        sidebar.pack_start(source_switcher, False, False, 0)
        sidebar.pack_start(self.source_stack, False, False, 0)

        # Dossier de sortie compact
        box_out = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.entry_out = Gtk.Entry()
        self.entry_out.set_text(os.path.join(os.path.expanduser("~"), "Musique", "Concerts"))
        self.entry_out.set_tooltip_text("Dossier de destination")
        self.entry_out.connect("changed", self._schedule_autosave)
        box_out.pack_start(self.entry_out, True, True, 0)
        btn_browse_out = Gtk.Button.new_from_icon_name("folder-open-symbolic", Gtk.IconSize.BUTTON)
        btn_browse_out.set_tooltip_text("Changer le dossier de sortie")
        btn_browse_out.connect("clicked", self.on_browse_output)
        box_out.pack_start(btn_browse_out, False, False, 0)
        url_action_size_group = Gtk.SizeGroup.new(Gtk.SizeGroupMode.HORIZONTAL)
        url_action_size_group.add_widget(self.btn_cookies)
        url_action_size_group.add_widget(btn_browse_out)
        sidebar.pack_start(box_out, False, False, 0)

        sidebar.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)

        # --- 2. MÉTHODE DE DÉCOUPAGE ---
        sidebar.pack_start(self._make_section_label("2. Méthode de découpage"), False, False, 0)

        self.mode_stack = Gtk.Stack()
        self.mode_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.mode_stack.set_transition_duration(150)

        lbl_chap = Gtk.Label(label="Utilise les chapitres intégrés au flux vidéo.", xalign=0.5, wrap=True)
        lbl_chap.set_justify(Gtk.Justification.CENTER)
        lbl_chap.set_halign(Gtk.Align.CENTER)
        lbl_chap.set_valign(Gtk.Align.CENTER)
        lbl_chap.set_opacity(0.75)
        self.mode_stack.add_titled(lbl_chap, "chapters", "Chapitres")

        grid_sil = Gtk.Grid(column_spacing=10, row_spacing=4)
        grid_sil.set_halign(Gtk.Align.CENTER)
        grid_sil.set_valign(Gtk.Align.CENTER)
        grid_sil.attach(Gtk.Label(label="Seuil (dB) :", xalign=1), 0, 0, 1, 1)
        self.spin_thresh = Gtk.SpinButton.new_with_range(-70, -10, 1)
        self.spin_thresh.set_value(-35)
        grid_sil.attach(self.spin_thresh, 1, 0, 1, 1)

        grid_sil.attach(Gtk.Label(label="Silence (s) :", xalign=1), 0, 1, 1, 1)
        self.spin_dur = Gtk.SpinButton.new_with_range(0.5, 15.0, 0.5)
        self.spin_dur.set_value(2.5)
        self.spin_dur.set_digits(1)
        grid_sil.attach(self.spin_dur, 1, 1, 1, 1)

        grid_sil.attach(Gtk.Label(label="Piste min (s) :", xalign=1), 0, 2, 1, 1)
        self.spin_min_track = Gtk.SpinButton.new_with_range(15, 600, 15)
        self.spin_min_track.set_value(90)
        grid_sil.attach(self.spin_min_track, 1, 2, 1, 1)

        self.mode_stack.add_titled(grid_sil, "silence", "Silences")

        mode_switcher = Gtk.StackSwitcher()
        mode_switcher.set_stack(self.mode_stack)
        mode_switcher.set_homogeneous(True)
        sidebar.pack_start(mode_switcher, False, False, 0)
        sidebar.pack_start(self.mode_stack, False, False, 0)

        sidebar.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)

        # --- 3. ALBUM & POCHETTE (1:1) ---
        sidebar.pack_start(self._make_section_label("3. Album & Pochette (1:1)"), False, False, 0)

        hbox_album = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        sidebar.pack_start(hbox_album, False, False, 0)

        # Aperçu pochette carré à gauche
        vbox_cov = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        hbox_album.pack_start(vbox_cov, False, False, 0)

        frame_img = Gtk.Frame()
        frame_img.get_style_context().add_class("cover-frame")
        self.cover_area = Gtk.DrawingArea()
        self._configure_cover_canvas(self.cover_area, 96)
        self.set_default_cover_icon()
        frame_img.add(self.cover_area)
        vbox_cov.pack_start(frame_img, False, False, 0)

        # Champs Artiste / Album / Année à droite de la pochette
        vbox_meta = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        hbox_album.pack_start(vbox_meta, True, True, 0)

        self.entry_artist = Gtk.Entry()
        self.entry_artist.set_placeholder_text("Artiste")
        self.entry_artist.connect("changed", self._schedule_autosave)
        vbox_meta.pack_start(self.entry_artist, False, False, 0)

        self.entry_album = Gtk.Entry()
        self.entry_album.set_placeholder_text("Titre de l'album")
        self.entry_album.connect("changed", self._schedule_autosave)
        vbox_meta.pack_start(self.entry_album, False, False, 0)

        self.entry_year = Gtk.Entry()
        self.entry_year.set_placeholder_text("Année")
        self.entry_year.set_max_length(4)
        self.entry_year.set_text(self.default_year)
        self.entry_year.connect("changed", self._on_year_entry_changed)
        vbox_meta.pack_start(self.entry_year, False, False, 0)

        # Boutons de pochette sur toute la largeur de la sidebar
        box_cov_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        box_cov_btns.set_homogeneous(True)
        sidebar.pack_start(box_cov_btns, False, False, 0)

        self.btn_choose_cover = Gtk.Button(label="Fichier")
        self.btn_choose_cover.connect("clicked", self.on_choose_cover_clicked)
        box_cov_btns.pack_start(self.btn_choose_cover, True, True, 0)

        self.btn_web_cover = Gtk.Button(label="Web")
        self.btn_web_cover.connect("clicked", self.on_web_cover_clicked)
        box_cov_btns.pack_start(self.btn_web_cover, True, True, 0)

        self.btn_paste_cover = Gtk.Button(label="Coller")
        self.btn_paste_cover.connect("clicked", self.on_paste_cover_clicked)
        box_cov_btns.pack_start(self.btn_paste_cover, True, True, 0)

        self.btn_clear_cover = Gtk.Button(label="✕")
        self.btn_clear_cover.set_sensitive(False)
        self.btn_clear_cover.connect("clicked", self.on_clear_cover_clicked)
        box_cov_btns.pack_start(self.btn_clear_cover, False, False, 0)

        sidebar.pack_start(
            Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL),
            False,
            False,
            2,
        )
        sidebar.pack_start(
            self._make_section_label("4. Traitement audio"),
            False,
            False,
            0,
        )

        box_audio_processing = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=2
        )
        sidebar.pack_start(box_audio_processing, False, False, 0)

        mastering_controls = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=4
        )
        box_audio_processing.pack_start(mastering_controls, False, False, 0)

        self.combo_mastering = Gtk.ComboBoxText()
        for preset in MASTERING_PRESETS:
            self.combo_mastering.append_text(preset)
        self.combo_mastering.set_active(0)
        self.combo_mastering.set_tooltip_text(
            "Préréglage de traitement audio appliqué lors de l'extraction"
        )
        self.combo_mastering.connect("changed", self._on_mastering_preset_changed)
        mastering_controls.pack_start(self.combo_mastering, True, True, 0)

        self.btn_mastering_help = Gtk.MenuButton(label="?")
        self.btn_mastering_help.set_relief(Gtk.ReliefStyle.NONE)
        self.btn_mastering_help.set_size_request(24, -1)
        self.btn_mastering_help.set_tooltip_text(
            "Comprendre les effets de mastering audio"
        )
        mastering_help_popover = Gtk.Popover.new(self.btn_mastering_help)
        mastering_help_popover.set_position(Gtk.PositionType.TOP)
        mastering_help_label = Gtk.Label()
        mastering_help_label.set_markup(
            "<b>Original</b>\n"
            "Aucun traitement audio, conserve le flux tel quel.\n\n"
            "<b>Clarté Live</b>\n"
            "Nettoie le grondement grave de salle (90 Hz), atténue le voile sourd "
            "des bas-médiums et met en valeur les voix et instruments.\n"
            "Idéal pour les enregistrements live un peu étouffés.\n\n"
            "<b>Dynamique Radio</b>\n"
            "Apporte de la rondeur dans les basses, homogénéise le volume et "
            "protège contre la saturation.\n"
            "Idéal pour l'écoute nomade ou en lecture aléatoire.\n\n"
            "<b>Immersion Live</b>\n"
            "Combine la clarté vocale et instrumentale avec un élargissement "
            "stéréo doux (+22 %) qui ouvre la scène sans dénaturer le centre.\n\n"
            "La pré-écoute (<b>Espace / ▶ Lecture</b>) applique l'effet en temps réel."
        )
        mastering_help_label.set_line_wrap(True)
        mastering_help_label.set_max_width_chars(48)
        mastering_help_label.set_xalign(0)
        mastering_help_label.set_margin_start(12)
        mastering_help_label.set_margin_end(12)
        mastering_help_label.set_margin_top(10)
        mastering_help_label.set_margin_bottom(10)
        mastering_help_popover.add(mastering_help_label)
        mastering_help_label.show()
        self.btn_mastering_help.set_popover(mastering_help_popover)
        mastering_controls.pack_start(self.btn_mastering_help, False, False, 0)

        self.chk_fade = Gtk.CheckButton(label="Fondu doux (0,5 s début/fin)")
        self.chk_fade.set_tooltip_text(
            "Désactivé en copie directe, qui ne ré-encode pas l'audio."
        )
        self.chk_fade.set_active(True)
        self.chk_fade.connect("toggled", self._schedule_autosave)
        box_audio_processing.pack_start(self.chk_fade, False, False, 0)

        self.chk_norm = Gtk.CheckButton(label="Normaliser le volume (EBU R128)")
        self.chk_norm.set_tooltip_text(
            "Désactivé en copie directe, qui ne ré-encode pas l'audio."
        )
        self.chk_norm.set_active(False)
        self.chk_norm.connect("toggled", self._on_preview_normalize_toggled)
        box_audio_processing.pack_start(self.chk_norm, False, False, 0)

        self.chk_trim_silence = Gtk.CheckButton(
            label="Supprimer les blancs début/fin"
        )
        self.chk_trim_silence.set_tooltip_text(
            "Retire automatiquement les silences purs au début et à la fin "
            "de chaque piste lors de l'export. Désactivé en copie directe."
        )
        self.chk_trim_silence.set_active(False)
        self.chk_trim_silence.connect("toggled", self._schedule_autosave)
        box_audio_processing.pack_start(
            self.chk_trim_silence, False, False, 0
        )

        sidebar_spacer = Gtk.Box()
        sidebar_spacer.set_vexpand(True)
        sidebar.pack_start(sidebar_spacer, True, True, 0)

        # Bouton principal d'analyse tout en bas de la sidebar
        self.btn_analyze = Gtk.Button.new_from_icon_name("system-search-symbolic", Gtk.IconSize.BUTTON)
        self.btn_analyze.set_label("Analyser le concert")
        self.btn_analyze.set_always_show_image(True)
        self.btn_analyze.get_style_context().add_class("suggested-action")
        self.btn_analyze.get_style_context().add_class("pill-btn")
        self.btn_analyze.set_size_request(-1, 38)
        self.btn_analyze.connect("clicked", self.on_analyze_clicked)
        sidebar.pack_start(self.btn_analyze, False, False, 0)

        # =====================================================================
        # COLONNE DROITE : ESPACE D'ANALYSE, ÉDITION ET EXPORTATION
        # =====================================================================
        right_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_start=16, margin_end=16, margin_top=14, margin_bottom=12)
        paned.pack_start(right_box, True, True, 0)

        # En-tête de la zone droite
        hbox_right_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        right_box.pack_start(hbox_right_top, False, False, 0)

        hbox_right_top.pack_start(
            self._make_section_label("PISTES DÉTECTÉES & ÉDITION"),
            False,
            False,
            0,
        )

        self.btn_wave_zoom = Gtk.ToggleButton(label="Zoom piste")
        self.btn_wave_zoom.set_tooltip_text("Agrandir l'onde sonore autour de la piste sélectionnée (±10s)")
        self.btn_wave_zoom.set_sensitive(False)
        self.btn_wave_zoom.connect("toggled", self.on_wave_zoom_toggled)
        hbox_right_top.pack_start(self.btn_wave_zoom, False, False, 6)

        self.lbl_wave_zoom = Gtk.Label(xalign=0)
        self.lbl_wave_zoom.set_opacity(0.65)
        self.lbl_wave_zoom.set_no_show_all(True)
        hbox_right_top.pack_start(self.lbl_wave_zoom, False, False, 0)

        self.lbl_summary = Gtk.Label(label="En attente d'analyse", xalign=1)
        self.lbl_summary.set_opacity(0.8)
        hbox_right_top.pack_end(self.lbl_summary, True, True, 0)

        # Onde sonore interactive (DrawingArea dans EventBox)
        self.last_wave_width = 0
        self.wave_eventbox = Gtk.EventBox()
        self.wave_eventbox.set_size_request(-1, 76)
        self.wave_eventbox.set_hexpand(True)
        self.wave_eventbox.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
            | Gdk.EventMask.SCROLL_MASK
        )
        self.wave_eventbox.connect("button-press-event", self.on_wave_clicked)
        self.wave_eventbox.connect("button-release-event", self.on_wave_released)
        self.wave_eventbox.connect("motion-notify-event", self.on_wave_motion)
        self.wave_eventbox.connect("leave-notify-event", self.on_wave_leave)
        self.wave_eventbox.connect("size-allocate", self.on_wave_resized)
        self.wave_eventbox.set_tooltip_text(
            "Clic gauche : sélectionner • Double-clic : scinder • Clic droit : supprimer ce passage\n"
            "Ctrl+molette : zoom • Shift+molette : défiler • "
            "←/→ : déplacer le curseur (±1 s, Shift ±0,1 s) • S : scinder au curseur"
        )

        self.wave_pixbuf = None
        self.wave_area = Gtk.DrawingArea()
        self.wave_area.set_size_request(200, 76)
        self.wave_area.set_hexpand(True)
        self.wave_area.connect("draw", self.on_wave_draw)
        self.wave_area.add_events(Gdk.EventMask.SCROLL_MASK)
        self.wave_area.connect("scroll-event", self.on_wave_scroll)
        self.wave_eventbox.add(self.wave_area)
        self.waveform_area = self.wave_area
        right_box.pack_start(self.wave_eventbox, False, False, 0)

        # Contrôles symétriques autour de la lecture, centrés sous l'onde.
        box_tools_row1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=24)
        box_tools_row1.set_halign(Gtk.Align.CENTER)
        right_box.pack_start(box_tools_row1, False, False, 0)

        start_controls = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=6
        )
        box_tools_row1.pack_start(start_controls, False, False, 0)

        self.btn_preview_audio = Gtk.Button(label="▶ Début (8s)")
        self.btn_preview_audio.set_tooltip_text(
            "Pré-écouter 8 secondes au début de la piste sélectionnée."
        )
        self.btn_preview_audio.set_sensitive(False)
        self.btn_preview_audio.connect(
            "clicked",
            lambda w: self.on_preview_audio_clicked(w, mode="start"),
        )
        start_controls.pack_start(
            self.btn_preview_audio, False, False, 0
        )

        box_start_nudge = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=2
        )
        start_controls.pack_start(box_start_nudge, False, False, 0)
        box_start_nudge.pack_start(
            Gtk.Label(label="Début :"), False, False, 2
        )
        self.btn_start_minus = Gtk.Button(label="-1s")
        self.btn_start_minus.set_sensitive(False)
        self.btn_start_minus.connect(
            "clicked", lambda _w: self.nudge_time("start", -1.0)
        )
        box_start_nudge.pack_start(
            self.btn_start_minus, False, False, 0
        )
        self.btn_start_plus = Gtk.Button(label="+1s")
        self.btn_start_plus.set_sensitive(False)
        self.btn_start_plus.connect(
            "clicked", lambda _w: self.nudge_time("start", 1.0)
        )
        box_start_nudge.pack_start(
            self.btn_start_plus, False, False, 0
        )

        center_controls = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=6
        )
        box_tools_row1.pack_start(center_controls, False, False, 0)

        self.btn_previous_track = Gtk.Button(label="⏮")
        self.btn_previous_track.set_tooltip_text("Piste précédente")
        self.btn_previous_track.set_sensitive(False)
        self.btn_previous_track.connect(
            "clicked", self.on_previous_track_clicked
        )
        center_controls.pack_start(
            self.btn_previous_track, False, False, 0
        )

        self.btn_play = Gtk.Button(label="▶")
        self.btn_play.set_tooltip_text("Lecture / Stop (Espace)")
        self.btn_preview_cursor = self.btn_play
        self.btn_preview_cursor.set_tooltip_text(
            "Lire depuis le curseur de l'onde jusqu'à la fin (Espace : lecture/stop)."
        )
        self.btn_preview_cursor.set_sensitive(False)
        self.btn_preview_cursor.connect(
            "clicked",
            lambda w: self.on_preview_audio_clicked(w, mode="cursor"),
        )
        center_controls.pack_start(
            self.btn_preview_cursor, False, False, 0
        )

        self.btn_next_track = Gtk.Button(label="⏭")
        self.btn_next_track.set_tooltip_text("Piste suivante")
        self.btn_next_track.set_sensitive(False)
        self.btn_next_track.connect("clicked", self.on_next_track_clicked)
        center_controls.pack_start(
            self.btn_next_track, False, False, 0
        )

        end_controls = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=6
        )
        box_tools_row1.pack_start(end_controls, False, False, 0)

        box_end_nudge = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=2
        )
        end_controls.pack_start(box_end_nudge, False, False, 0)
        box_end_nudge.pack_start(
            Gtk.Label(label="Fin :"), False, False, 2
        )
        self.btn_end_minus = Gtk.Button(label="-1s")
        self.btn_end_minus.set_sensitive(False)
        self.btn_end_minus.connect(
            "clicked", lambda _w: self.nudge_time("end", -1.0)
        )
        box_end_nudge.pack_start(
            self.btn_end_minus, False, False, 0
        )
        self.btn_end_plus = Gtk.Button(label="+1s")
        self.btn_end_plus.set_sensitive(False)
        self.btn_end_plus.connect(
            "clicked", lambda _w: self.nudge_time("end", 1.0)
        )
        box_end_nudge.pack_start(
            self.btn_end_plus, False, False, 0
        )

        self.btn_preview_end = Gtk.Button(label="▶ Fin (5s)")
        self.btn_preview_end.set_sensitive(False)
        self.btn_preview_end.connect(
            "clicked",
            lambda w: self.on_preview_audio_clicked(w, mode="end"),
        )
        end_controls.pack_start(
            self.btn_preview_end, False, False, 0
        )

        self.btn_split = Gtk.Button.new_from_icon_name("edit-cut-symbolic", Gtk.IconSize.BUTTON)
        self.btn_split.set_label("Scinder")
        self.btn_split.set_always_show_image(True)
        self.btn_split.set_margin_start(14)
        self.btn_split.get_style_context().add_class("suggested-action")
        self.btn_split.set_tooltip_text(
            "Scinder la piste sélectionnée à un point choisi "
            "(S : scinder au curseur de l'onde)."
        )
        self.btn_split.set_sensitive(False)
        self.btn_split.connect("clicked", self.on_split_clicked)
        end_controls.pack_start(self.btn_split, False, False, 0)

        shortcuts_hint = Gtk.Label(
            label="Espace : Lecture • ←/→ : Curseur • S : Scinder • I/O : Caler • "
            "M : Marqueur • T : Transition • Ctrl+Z : Annuler • Ctrl+? : Aide"
        )
        shortcuts_hint.set_tooltip_text(
            "Espace : Lecture/Stop • ←/→ : Curseur (±1s, +Shift ±0,1s) • "
            "S : Scinder • I/O : Caler début/fin • M : Marqueur (Ctrl+M : Découper) • "
            "T : Transition • Suppr : Supprimer • Ctrl+Z : Annuler • Ctrl+S : Sauver"
        )
        shortcuts_hint.get_style_context().add_class("shortcuts-hint")
        shortcuts_hint.set_xalign(0.5)
        shortcuts_hint.set_line_wrap(False)
        shortcuts_hint.set_ellipsize(Pango.EllipsizeMode.END)
        shortcuts_hint.set_hexpand(True)
        shortcuts_hint.set_opacity(0.65)
        shortcuts_hint.set_margin_start(4)
        shortcuts_hint.set_margin_top(2)
        shortcuts_hint.set_margin_bottom(2)
        right_box.pack_start(shortcuts_hint, False, False, 0)

        # Tableau des pistes (occupe tout l'espace central)
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_shadow_type(Gtk.ShadowType.IN)
        right_box.pack_start(scrolled, True, True, 0)

        self.liststore = Gtk.ListStore(bool, str, str, str, str, str)
        self.liststore.connect("row-changed", self._schedule_autosave)
        self.treeview = Gtk.TreeView(model=self.liststore)
        self.treeview.connect("key-press-event", self.on_tree_key_press)
        self.treeview.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.treeview.connect("button-press-event", self.on_tree_button_press)
        self.tree_context_menu = Gtk.Menu()
        trim_menu_item = Gtk.MenuItem(label="✂ Rogner intros / applaudissements")
        trim_menu_item.connect("activate", self.on_trim_selected_segments)
        self.tree_context_menu.append(trim_menu_item)
        self.tree_context_menu.show_all()

        selection = self.treeview.get_selection()
        selection.set_mode(Gtk.SelectionMode.MULTIPLE)
        selection.connect("changed", self.on_selection_changed)

        r_enabled = Gtk.CellRendererToggle()
        r_enabled.connect("toggled", self.on_segment_enabled_toggled)
        c_enabled = Gtk.TreeViewColumn("Exporter", r_enabled, active=0)
        c_enabled.set_min_width(64)
        self.treeview.append_column(c_enabled)

        r_num = Gtk.CellRendererText()
        r_num.set_property("xalign", 0.5)
        c_num = Gtk.TreeViewColumn("#", r_num, text=1)
        c_num.set_min_width(45)
        self.treeview.append_column(c_num)

        self.r_title = Gtk.CellRendererText()
        self.r_title.set_property("editable", True)
        self.r_title.connect("edited", self.on_title_edited)
        self.r_title.connect(
            "editing-started",
            self.on_title_editing_started,
        )
        c_title = Gtk.TreeViewColumn("Nom de la piste (double-clic pour renommer)", self.r_title, text=2)
        c_title.set_min_width(300)
        c_title.set_expand(True)
        self.treeview.append_column(c_title)

        for title, col_id in [("Début", 3), ("Fin", 4), ("Durée", 5)]:
            renderer = Gtk.CellRendererText()
            renderer.set_property("xalign", 0.5)
            if col_id in (3, 4):
                renderer.set_property("editable", True)
                renderer.connect("edited", self.on_time_edited, col_id)
            column = Gtk.TreeViewColumn(title, renderer, text=col_id)
            column.set_min_width(80)
            self.treeview.append_column(column)

        scrolled.add(self.treeview)

        # Barre d'édition de la liste des pistes.
        box_tools_row2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        right_box.pack_start(box_tools_row2, False, False, 0)

        self.btn_rename = Gtk.Button(label="Renommer")
        self.btn_rename.set_sensitive(False)
        self.btn_rename.connect("clicked", self.on_rename_clicked)
        box_tools_row2.set_halign(Gtk.Align.CENTER)
        box_tools_row2.pack_start(self.btn_rename, False, False, 0)

        self.btn_paste_list = Gtk.Button(label="Coller une tracklist...")
        self.btn_paste_list.set_sensitive(False)
        self.btn_paste_list.connect("clicked", self.on_paste_list_clicked)
        box_tools_row2.pack_start(self.btn_paste_list, False, False, 0)

        self.btn_merge = Gtk.Button(label="Fusionner")
        self.btn_merge.set_sensitive(False)
        self.btn_merge.connect("clicked", self.on_merge_clicked)
        box_tools_row2.pack_start(self.btn_merge, False, False, 0)

        self.btn_clean_short = Gtk.Button.new_from_icon_name("edit-clear-symbolic", Gtk.IconSize.BUTTON)
        self.btn_clean_short.set_label("Nettoyer < 30s")
        self.btn_clean_short.set_always_show_image(True)
        self.btn_clean_short.set_tooltip_text(
            "Supprimer en une fois les pistes de moins de 30 secondes (Ctrl+Z pour annuler)."
        )
        self.btn_clean_short.connect("clicked", self.on_clean_short_segments)
        box_tools_row2.pack_start(self.btn_clean_short, False, False, 0)

        self.btn_undo = Gtk.Button(label="↶ Annuler")
        self.btn_undo.set_tooltip_text("Annuler la dernière modification (Ctrl+Z)")
        self.btn_undo.set_sensitive(False)
        self.btn_undo.connect("clicked", self.on_undo_clicked)
        box_tools_row2.pack_start(self.btn_undo, False, False, 0)

        self.btn_delete = Gtk.Button(label="Supprimer")
        self.btn_delete.set_tooltip_text("Supprimer la/les piste(s) sélectionnée(s) (Suppr).")
        self.btn_delete.get_style_context().add_class("destructive-action")
        self.btn_delete.set_sensitive(False)
        self.btn_delete.connect("clicked", self.on_delete_clicked)
        box_tools_row2.pack_start(self.btn_delete, False, False, 0)

        self.lbl_status = Gtk.Label(label="Prêt", xalign=0)
        self.lbl_status.set_ellipsize(Pango.EllipsizeMode.END)
        right_box.pack_start(self.lbl_status, False, False, 0)

        self.progressbar = Gtk.ProgressBar()
        right_box.pack_start(self.progressbar, False, False, 0)

        box_export = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        right_box.pack_start(box_export, False, False, 0)

        box_export.pack_start(Gtk.Label(label="Format :"), False, False, 0)
        self.combo_fmt = Gtk.ComboBoxText()
        for fmt in EXPORT_FORMATS:
            self.combo_fmt.append_text(fmt)
        self.combo_fmt.set_active(0)
        self.combo_fmt.connect("changed", self.on_export_format_changed)
        self.combo_fmt.connect("changed", self._schedule_autosave)
        self.on_export_format_changed(self.combo_fmt)
        box_export.pack_start(self.combo_fmt, False, False, 0)

        self.btn_extract = Gtk.Button(label="Extraire les pistes")
        self.btn_extract.get_style_context().add_class("suggested-action")
        self.btn_extract.get_style_context().add_class("pill-btn")
        self.btn_extract.set_sensitive(False)
        self.btn_extract.connect("clicked", self.on_extract_clicked)
        box_export.pack_end(self.btn_extract, False, False, 0)

        self.btn_open_folder = Gtk.Button.new_from_icon_name("folder-open-symbolic", Gtk.IconSize.BUTTON)
        self.btn_open_folder.set_label("Ouvrir le dossier")
        self.btn_open_folder.set_always_show_image(True)
        self.btn_open_folder.set_sensitive(False)
        self.btn_open_folder.connect("clicked", self.on_open_folder_clicked)
        box_export.pack_end(self.btn_open_folder, False, False, 0)

        right_box.reorder_child(scrolled, 1)
        right_box.reorder_child(box_tools_row2, 2)
        right_box.reorder_child(self.wave_eventbox, 3)
        right_box.reorder_child(box_tools_row1, 4)
        right_box.reorder_child(shortcuts_hint, 5)

    # --- FORME D'ONDE INTERACTIVE (CAIRO) AVEC ZOOM PISTE ---
    def on_wave_zoom_toggled(self, btn):
        self.wave_zoom_mode = btn.get_active()
        if self.wave_zoom_mode:
            if self.wave_zoom > 1.0:
                btn.set_active(False)
                return
            if not (0 <= self.selected_track_idx < len(self.detected_segments)):
                self.wave_zoom_mode = False
                btn.set_active(False)
                return
            self._zoom_to_selected_track()
        else:
            self.wave_zoom = 1.0
            self.wave_offset = 0.0
            self._update_wave_zoom_label()
        self.refresh_waveform_image()

    def on_export_format_changed(self, combo):
        copy_mode = combo.get_active_text() == DIRECT_COPY_FORMAT
        self.chk_fade.set_sensitive(not copy_mode)
        self.chk_norm.set_sensitive(not copy_mode)
        self.chk_trim_silence.set_sensitive(not copy_mode)

    def _get_preview_af_filter(self):
        preset = self.combo_mastering.get_active_text()
        filters = []
        mastering_filter = MASTERING_PRESET_FILTERS.get(preset)
        if mastering_filter:
            filters.append(mastering_filter)
        if self.chk_norm.get_active():
            filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
        return ",".join(filters)

    def _on_mastering_preset_changed(self, combo):
        self._schedule_autosave(combo)
        self._restart_continuous_preview_if_running()

    def _on_preview_normalize_toggled(self, checkbox):
        self._schedule_autosave(checkbox)
        self._restart_continuous_preview_if_running()

    def _restart_continuous_preview_if_running(self):
        if (
            self.active_preview_mode == "cursor"
            and self._preview_is_running()
        ):
            self.stop_audio_preview(reset_controls=False)
            self.on_preview_audio_clicked(None, mode="cursor")

    def _get_visible_time_range(self):
        if self.total_duration <= 0:
            return 0.0, 0.0
        self.wave_zoom = min(20.0, max(1.0, self.wave_zoom))
        visible_duration = self.total_duration / self.wave_zoom
        scrollable = max(0.0, self.total_duration - visible_duration)
        self.wave_offset = min(1.0, max(0.0, self.wave_offset))
        view_start = self.wave_offset * scrollable
        return view_start, view_start + visible_duration

    def _update_wave_zoom_label(self):
        if not hasattr(self, "lbl_wave_zoom"):
            return
        if self.wave_zoom > 1.0:
            self.lbl_wave_zoom.set_text(f"Zoom {self.wave_zoom:.1f}x")
            self.lbl_wave_zoom.show()
        else:
            self.lbl_wave_zoom.hide()

    def _zoom_to_selected_track(self):
        if not (0 <= self.selected_track_idx < len(self.detected_segments)):
            return
        start, end, _, _ = self.detected_segments[self.selected_track_idx]
        view_start = max(0.0, start - 10.0)
        view_end = min(self.total_duration, end + 10.0)
        target_duration = max(1.0, view_end - view_start)
        self.wave_zoom = min(20.0, max(1.0, self.total_duration / target_duration))
        visible_duration = self.total_duration / self.wave_zoom
        centered_start = (start + end - visible_duration) / 2.0
        scrollable = max(0.0, self.total_duration - visible_duration)
        self.wave_offset = (
            min(1.0, max(0.0, centered_start / scrollable))
            if scrollable > 0
            else 0.0
        )
        self._update_wave_zoom_label()

    def on_wave_scroll(self, widget, event):
        if self.total_duration <= 0:
            return False

        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(event.state & Gdk.ModifierType.SHIFT_MASK)
        direction = event.direction
        delta_x = 0.0
        delta_y = 0.0
        smooth = direction == Gdk.ScrollDirection.SMOOTH
        if smooth:
            _, delta_x, delta_y = event.get_scroll_deltas()
        else:
            delta_y = {
                Gdk.ScrollDirection.UP: -1.0,
                Gdk.ScrollDirection.DOWN: 1.0,
            }.get(direction, 0.0)
            delta_x = {
                Gdk.ScrollDirection.LEFT: -1.0,
                Gdk.ScrollDirection.RIGHT: 1.0,
            }.get(direction, 0.0)

        v_start, v_end = self._get_visible_time_range()
        visible_duration = v_end - v_start
        width = max(1, widget.get_allocated_width())
        if ctrl:
            scroll = delta_y
            if scroll == 0:
                return False
            anchor_x = min(1.0, max(0.0, event.x / width))
            anchor_time = v_start + anchor_x * visible_duration
            new_zoom = min(20.0, max(1.0, self.wave_zoom * (1.2 ** -scroll)))
            new_visible_duration = self.total_duration / new_zoom
            scrollable = max(0.0, self.total_duration - new_visible_duration)
            new_start = anchor_time - anchor_x * new_visible_duration
            self.wave_zoom = new_zoom
            self.wave_offset = (
                min(1.0, max(0.0, new_start / scrollable))
                if scrollable > 0
                else 0.0
            )
        elif self.wave_zoom > 1.0 and (shift or delta_x != 0.0):
            scroll = delta_x if delta_x != 0.0 else delta_y
            if scroll == 0:
                return False
            self.wave_offset = min(1.0, max(0.0, self.wave_offset + scroll * 0.05))
        else:
            return False

        self._update_wave_zoom_label()
        self.refresh_waveform_image()
        return True

    def compute_waveform(self, ffmpeg_bin, filepath, num_bins=12000):
        try:
            cmd = [
                ffmpeg_bin, "-v", "error", "-vn", "-sn", "-dn", "-i", filepath,
                "-ac", "1", "-ar", "8000", "-f", "s16le", "-"
            ]
            p_wave = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=(platform.system() != "Windows"),
            )
            self.active_process = p_wave
            stdout_data, _ = p_wave.communicate()
            self.active_process = None
            if self.cancel_requested:
                raise InterruptedError("Analyse annulée par l'utilisateur.")
            class _WRes: pass
            res = _WRes()
            res.stdout = stdout_data
            samples = array.array("h")
            samples.frombytes(res.stdout[: len(res.stdout) - (len(res.stdout) % 2)])
            if not samples:
                return []
            step = max(1, (len(samples) + num_bins - 1) // num_bins)
            peaks = []
            for start in range(0, len(samples), step):
                end = min(len(samples), start + step)
                peak = 0
                for index in range(start, end):
                    peak = max(peak, abs(samples[index]))
                peaks.append(peak / 32768.0)
            max_p = max(peaks) if peaks else 1.0
            if max_p > 0:
                peaks = [min(1.0, peak / max_p) for peak in peaks]
            return peaks[:num_bins]
        except InterruptedError:
            raise
        except Exception:
            logging.warning(
                "Impossible de générer l'onde sonore pour %s.",
                filepath,
                exc_info=True,
            )
            return []

    def _find_nearest_silence_dip(self, target_time, window_sec=2.0):
        if not self.waveform_peaks or self.total_duration <= 0:
            return None

        sample_count = len(self.waveform_peaks)
        half_window = window_sec / max(1.0, self.wave_zoom * 0.5)
        start_time = max(0.0, target_time - half_window)
        end_time = min(self.total_duration, target_time + half_window)
        start_idx = max(0, int(start_time / self.total_duration * sample_count))
        end_idx = min(
            sample_count,
            int(end_time / self.total_duration * sample_count) + 1,
        )
        amplitudes = []
        for sample_idx in range(start_idx, end_idx):
            point = self.waveform_peaks[sample_idx]
            if isinstance(point, dict):
                amplitude = point.get("amplitude", point.get("amp", 0.0))
            elif isinstance(point, (tuple, list)):
                amplitude = point[0] if point else 0.0
            else:
                amplitude = point
            try:
                amplitude = float(amplitude)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(amplitude):
                amplitudes.append((sample_idx, amplitude))

        if not amplitudes:
            return None
        mean_amp = sum(amplitude for _, amplitude in amplitudes) / len(amplitudes)
        min_idx, min_amp = min(amplitudes, key=lambda sample: sample[1])
        if mean_amp <= 0 or min_amp >= 0.45 * mean_amp:
            return None

        dip_time = min_idx / sample_count * self.total_duration
        for start, end, _, _ in self.detected_segments:
            if min(abs(dip_time - start), abs(dip_time - end)) < 0.15:
                return None
        return dip_time

    def on_wave_resized(self, widget, rect):
        if rect.width > 50 and abs(rect.width - self.last_wave_width) > 2:
            self.last_wave_width = rect.width
            GLib.idle_add(self.refresh_waveform_image)

    def refresh_waveform_image(self):
        if not hasattr(self, "wave_area"):
            return
        alloc_w = self.wave_area.get_allocated_width()
        w = alloc_w if alloc_w > 50 else 600
        h = 76
        cy = h / 2.0

        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        ctx = cairo.Context(surface)

        # Fond sombre contrasté avec bordure fine
        ctx.set_source_rgb(0.09, 0.11, 0.15)
        ctx.rectangle(0, 0, w, h)
        ctx.fill()

        ctx.set_source_rgba(1.0, 1.0, 1.0, 0.15)
        ctx.set_line_width(1.0)
        ctx.rectangle(0.5, 0.5, w - 1, h - 1)
        ctx.stroke()

        # Ligne centrale
        ctx.set_source_rgba(1.0, 1.0, 1.0, 0.12)
        ctx.move_to(0, cy)
        ctx.line_to(w, cy)
        ctx.stroke()

        if self.waveform_peaks and self.total_duration > 0:
            v_start, v_end = self._get_visible_time_range()
            v_dur = max(0.1, v_end - v_start)

            def time_to_x(t):
                return ((t - v_start) / v_dur) * w

            # Zones des pistes
            for idx, (s, e, _, _) in enumerate(self.detected_segments):
                if e < v_start or s > v_end:
                    continue
                x1 = max(0.0, time_to_x(s))
                x2 = min(float(w), time_to_x(e))
                if idx == self.selected_track_idx:
                    ctx.set_source_rgba(0.02, 0.52, 0.78, 0.30)
                else:
                    ctx.set_source_rgba(1.0, 1.0, 1.0, 0.05 if idx % 2 == 0 else 0.01)
                ctx.rectangle(x1, 0, max(1.0, x2 - x1), h)
                ctx.fill()

            # Barres d'amplitude
            n = len(self.waveform_peaks)
            i_start = max(0, int((v_start / self.total_duration) * n))
            i_end = min(n, int((v_end / self.total_duration) * n) + 1)
            visible_peaks = self.waveform_peaks[i_start:i_end]
            m = len(visible_peaks)

            if m > 0:
                bar_w = max(1.5, (w / m) * 0.75)
                for j, point in enumerate(visible_peaks):
                    if isinstance(point, dict):
                        amp = point.get("amplitude", point.get("amp", 0.0))
                    elif isinstance(point, (tuple, list)):
                        amp = point[0] if point else 0.0
                    else:
                        amp = point
                    x = (j / m) * w
                    t_pos = v_start + (j / m) * v_dur
                    is_sel = False
                    if 0 <= self.selected_track_idx < len(self.detected_segments):
                        s_sel, e_sel, _, _ = self.detected_segments[self.selected_track_idx]
                        is_sel = (s_sel <= t_pos <= e_sel)

                    if is_sel:
                        ctx.set_source_rgb(0.58, 0.88, 1.0)
                    else:
                        ctx.set_source_rgb(0.30, 0.64, 1.0)

                    bar_h = max(2.0, amp * (h - 14))
                    ctx.rectangle(x, cy - bar_h / 2.0, bar_w, bar_h)
                    ctx.fill()

            # Repères verticaux rouges de découpe (plus épais si survolés/déplacés)
            for idx, (s, e, _, _) in enumerate(self.detected_segments):
                for edge_name, t_edge in (("start", s), ("end", e)):
                    if v_start <= t_edge <= v_end:
                        xe = time_to_x(t_edge)
                        is_active_edge = (idx == self.selected_track_idx and (self.dragging_edge == edge_name or self.hover_edge == edge_name))
                        ctx.set_line_width(3.0 if is_active_edge else 1.5)
                        if is_active_edge:
                            ctx.set_source_rgb(1.0, 0.80, 0.20)
                        else:
                            ctx.set_source_rgb(0.96, 0.35, 0.35)
                        ctx.move_to(xe, 0)
                        ctx.line_to(xe, h)
                        ctx.stroke()

            # Marqueurs verts pointillés, avec un fanion distinct des repères de pistes.
            ctx.set_source_rgb(46 / 255.0, 194 / 255.0, 126 / 255.0)
            for marker in self.markers:
                if v_start <= marker <= v_end:
                    xm = time_to_x(marker)
                    ctx.set_line_width(1.5)
                    ctx.set_dash([1.5, 2.5])
                    ctx.move_to(xm, 8)
                    ctx.line_to(xm, h)
                    ctx.stroke()
                    ctx.set_dash([])
                    ctx.move_to(xm - 4, 0)
                    ctx.line_to(xm + 4, 0)
                    ctx.line_to(xm, 7)
                    ctx.close_path()
                    ctx.fill()

            if (
                self.hover_snap_time is not None
                and v_start <= self.hover_snap_time <= v_end
            ):
                xsnap = time_to_x(self.hover_snap_time)
                ctx.set_source_rgb(0x62 / 255.0, 0xA0 / 255.0, 0xEA / 255.0)
                ctx.set_line_width(1.2)
                ctx.set_dash([2.0, 3.0])
                ctx.move_to(xsnap, 0)
                ctx.line_to(xsnap, h)
                ctx.stroke()
                ctx.set_dash([])
                ctx.arc(xsnap, 6, 3.0, 0, 2 * math.pi)
                ctx.fill()

            # Repère fixe du dernier clic sur l'onde sonore (blanc/ambre)
            if self.last_wave_click_time is not None and v_start <= self.last_wave_click_time <= v_end:
                xc = time_to_x(self.last_wave_click_time)
                ctx.set_source_rgba(1.0, 0.85, 0.35, 0.90)
                ctx.set_line_width(1.5)
                ctx.set_dash([4.0, 3.0])
                ctx.move_to(xc, 0)
                ctx.line_to(xc, h)
                ctx.stroke()
                ctx.set_dash([])

                # Petit losange en haut du repère de clic
                ctx.move_to(xc, 0)
                ctx.line_to(xc + 4, 5)
                ctx.line_to(xc, 10)
                ctx.line_to(xc - 4, 5)
                ctx.close_path()
                ctx.fill()

            # Curseur de lecture animé en temps réel (vert émeraude)
            if self.playback_position is not None and v_start <= self.playback_position <= v_end:
                xp = time_to_x(self.playback_position)
                ctx.set_source_rgb(0.18, 0.85, 0.45)
                ctx.set_line_width(2.2)
                ctx.move_to(xp, 0)
                ctx.line_to(xp, h)
                ctx.stroke()

                # Petit triangle indicateur en haut du curseur
                ctx.move_to(xp - 5, 0)
                ctx.line_to(xp + 5, 0)
                ctx.line_to(xp, 7)
                ctx.close_path()
                ctx.fill()

        self.wave_pixbuf = Gdk.pixbuf_get_from_surface(surface, 0, 0, w, h)
        self.wave_area.queue_draw()

    def on_wave_draw(self, widget, cr):
        _w, _h, _r = widget.get_allocated_width(), widget.get_allocated_height(), 8.0
        cr.save(); cr.new_sub_path()
        cr.arc(_w-_r-0.5,_r+0.5,_r,-1.5708,0); cr.arc(_w-_r-0.5,_h-_r-0.5,_r,0,1.5708); cr.arc(_r+0.5,_h-_r-0.5,_r,1.5708,3.1416); cr.arc(_r+0.5,_r+0.5,_r,3.1416,4.7124)
        cr.close_path(); cr.clip()
        if self.wave_pixbuf is not None:
            Gdk.cairo_set_source_pixbuf(cr, self.wave_pixbuf, 0, 0)
            cr.paint()
        return False
        cr.restore(); cr.new_sub_path()
        cr.arc(_w-_r-0.5,_r+0.5,_r,-1.5708,0); cr.arc(_w-_r-0.5,_h-_r-0.5,_r,0,1.5708); cr.arc(_r+0.5,_h-_r-0.5,_r,1.5708,3.1416); cr.arc(_r+0.5,_r+0.5,_r,3.1416,4.7124)
        cr.close_path(); cr.set_source_rgba(0.5,0.5,0.5,0.25); cr.set_line_width(1.0); cr.stroke()

    def _detect_edge_near_x(self, x_pos, width):
        if not (0 <= self.selected_track_idx < len(self.detected_segments)) or self.total_duration <= 0:
            return None
        v_start, v_end = self._get_visible_time_range()
        v_dur = max(0.1, v_end - v_start)
        s, e, _, _ = self.detected_segments[self.selected_track_idx]
        xs = ((s - v_start) / v_dur) * width
        xe = ((e - v_start) / v_dur) * width
        if abs(x_pos - xs) <= 8:
            return "start"
        if abs(x_pos - xe) <= 8:
            return "end"
        return None

    def on_wave_leave(self, widget, event):
        self.hover_snap_time = None
        if not self.dragging_edge:
            self.hover_edge = None
            win = widget.get_window()
            if win:
                win.set_cursor(None)
        self.refresh_waveform_image()

    def on_wave_motion(self, widget, event):
        if not self.detected_segments or self.total_duration <= 0:
            return
        w = max(1, widget.get_allocated_width())
        win = widget.get_window()
        alt_pressed = bool(event.state & Gdk.ModifierType.MOD1_MASK)
        v_start, v_end = self._get_visible_time_range()

        if self.dragging_edge and 0 <= self.selected_track_idx < len(self.detected_segments):
            new_t = max(0.0, min(self.total_duration, v_start + (event.x / w) * (v_end - v_start)))
            if not alt_pressed:
                snap_t = self._find_nearest_silence_dip(new_t, window_sec=1.5)
                if snap_t is not None:
                    new_t = snap_t
            self.hover_snap_time = None
            idx = self.selected_track_idx
            s, e, title, enabled = self.detected_segments[idx]
            if self.dragging_edge == "start":
                min_s = self.detected_segments[idx - 1][1] if idx > 0 else 0.0
                s = min(e - 1.0, max(min_s, new_t))
            else:
                max_e = self.detected_segments[idx + 1][0] if idx + 1 < len(self.detected_segments) else self.total_duration
                e = max(s + 1.0, min(max_e, new_t))
            self.detected_segments[idx] = (s, e, title, enabled)
            self.liststore[idx][3] = self.format_time(s)
            self.liststore[idx][4] = self.format_time(e)
            self.liststore[idx][5] = self.format_time(e - s)
            self.refresh_waveform_image()
            return

        edge = self._detect_edge_near_x(event.x, w)
        if edge != self.hover_edge:
            self.hover_edge = edge
            if win:
                cursor = Gdk.Cursor.new_from_name(Gdk.Display.get_default(), "ew-resize") if edge else None
                win.set_cursor(cursor)
            self.refresh_waveform_image()
        hover_time = max(
            0.0,
            min(
                self.total_duration,
                v_start + (event.x / w) * (v_end - v_start),
            ),
        )
        snap_time = None
        if self.hover_edge is None and not alt_pressed:
            snap_time = self._find_nearest_silence_dip(
                hover_time, window_sec=2.0
            )
        if snap_time != self.hover_snap_time:
            self.hover_snap_time = snap_time
            self.refresh_waveform_image()

    def on_wave_released(self, widget, event):
        if self.dragging_edge:
            self.dragging_edge = None
            self.refresh_waveform_image()

    def on_wave_clicked(self, widget, event):
        if not self.detected_segments or self.total_duration <= 0:
            return
        w = widget.get_allocated_width()
        v_start, v_end = self._get_visible_time_range()
        click_time = max(v_start, min(v_end, v_start + (event.x / w) * (v_end - v_start)))

        # Double-clic gauche (prioritaire, y compris en mode Zoom)
        if event.button == 1 and event.type == Gdk.EventType._2BUTTON_PRESS:
            self.dragging_edge = None
            alt_pressed = bool(event.state & Gdk.ModifierType.MOD1_MASK)
            snap_time = None if alt_pressed else self.hover_snap_time
            if not alt_pressed and snap_time is None:
                snap_time = self._find_nearest_silence_dip(
                    click_time, window_sec=2.0
                )
            for idx, (s, e, _, _) in enumerate(self.detected_segments):
                if s + 0.5 < click_time < e - 0.5:
                    cut_time = (
                        snap_time
                        if not alt_pressed
                        and snap_time is not None
                        and s + 0.5 < snap_time < e - 0.5
                        else click_time
                    )
                    self._split_segment_at_time(idx, cut_time)
                    return
            # Double-clic dans une zone vide : créer une nouvelle piste dans cet espace
            gap_start, gap_end, insert_pos = 0.0, self.total_duration, len(self.detected_segments)
            for idx, (s, e, _, _) in enumerate(self.detected_segments):
                if click_time < s:
                    gap_end = s
                    insert_pos = idx
                    break
                gap_start = e
            if gap_end - gap_start >= 1.0:
                self.save_undo_state()
                new_seg = (gap_start, gap_end, f"Piste {insert_pos+1:02d}", True)
                new_list = self.detected_segments[:insert_pos] + [new_seg] + self.detected_segments[insert_pos:]
                self.detected_segments = self._renumber_segments(new_list)
                self.selected_track_idx = insert_pos
                self._populate_tree(self.detected_segments, self.total_duration)
                self.set_buttons_sensitive(True)
            return

        # Clic gauche près d'un repère de la piste sélectionnée : démarrer le déplacement manuel
        if event.button == 1 and event.type == Gdk.EventType.BUTTON_PRESS:
            edge = self._detect_edge_near_x(event.x, w)
            if edge:
                self.save_undo_state()
                self.dragging_edge = edge
                self.hover_snap_time = None
                self.refresh_waveform_image()
                return

        # Clic droit : supprimer directement le segment (ex. discours / interview)
        if event.button == 3 and event.type == Gdk.EventType.BUTTON_PRESS:
            for idx, (s, e, _, _) in enumerate(self.detected_segments):
                if s <= click_time <= e:
                    self.save_undo_state()
                    del self.detected_segments[idx]
                    self.detected_segments = self._renumber_segments(self.detected_segments)
                    self.selected_track_idx = -1
                    self._populate_tree(self.detected_segments, self.total_duration)
                    self.set_buttons_sensitive(True)
                    return

        # Mémoriser et afficher immédiatement le repère cliqué sur l'onde sonore
        self.last_wave_click_time = click_time
        if hasattr(self, "btn_preview_cursor"):
            self.btn_preview_cursor.set_sensitive(True)
        self.refresh_waveform_image()

        # Clic milieu (molette) : lancer la lecture à cet endroit de l'onde
        if event.button == 2 and event.type == Gdk.EventType.BUTTON_PRESS:
            self.on_preview_audio_clicked(None, mode="cursor")
            return

        # En mode Zoom, conserver la piste et le zoom actifs lors d'un clic de repérage
        if self.wave_zoom_mode:
            return

        # Simple clic gauche : sélectionner la piste correspondante dans le tableau
        for idx, (s, e, _, _) in enumerate(self.detected_segments):
            if s <= click_time <= e:
                if idx != self.selected_track_idx:
                    sel = self.treeview.get_selection()
                    sel.unselect_all()
                    path = Gtk.TreePath.new_from_indices([idx])
                    sel.select_path(path)
                    self.treeview.scroll_to_cell(path, None, False, 0, 0)
                break

    # --- RECHERCHE DE POCHETTE EN LIGNE (ITUNES + GOOGLE IMAGES) ---
    def on_web_cover_clicked(self, widget):
        artist = self.entry_artist.get_text().strip()
        album = self.entry_album.get_text().strip()
        default_query = f"{artist} {album}".strip()
        if not default_query and self.current_target_file:
            default_query = os.path.splitext(os.path.basename(self.current_target_file))[0]

        dialog = Gtk.Dialog(title="Rechercher une pochette en ligne", transient_for=self, flags=0)
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, "Appliquer la sélection", Gtk.ResponseType.OK)
        dialog.set_default_size(560, 440)

        original_crop = (
            self.cover_crop_offset,
            self.cover_crop_offset_y,
            self.cover_zoom,
        )
        selected_cover = {
            "source": None,
            "path": None,
            "url": None,
        }
        dialog_state = {
            "closed": False,
            "search_generation": 0,
        }
        clipboard_image_counter = 0
        clipboard_covers = {}

        box = dialog.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)

        hbox_search = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.pack_start(hbox_search, False, False, 0)

        entry_q = Gtk.Entry()
        entry_q.set_text(default_query)
        entry_q.set_placeholder_text("Artiste et titre de l'album...")
        hbox_search.pack_start(entry_q, True, True, 0)

        btn_search = Gtk.Button(label="Rechercher")
        btn_search.get_style_context().add_class("suggested-action")
        hbox_search.pack_start(btn_search, False, False, 0)

        btn_google = Gtk.Button(label="Google Images ↗")
        hbox_search.pack_start(btn_google, False, False, 0)

        btn_paste = Gtk.Button.new_from_icon_name("edit-paste-symbolic", Gtk.IconSize.BUTTON)
        btn_paste.set_label("Coller l'image copiée")
        btn_paste.set_always_show_image(True)
        btn_paste.set_tooltip_text(
            "Coller depuis le presse-papiers (Ctrl+V), puis cadrer l'image."
        )
        dialog.get_action_area().pack_start(btn_paste, False, False, 0)

        lbl_info = Gtk.Label(
            label=(
                "Sélectionnez une pochette ou collez une image. "
                "Glisser : cadrer • Molette : zoom • Double-clic : recentrer."
            ),
            xalign=0,
        )
        lbl_info.set_line_wrap(True)
        box.pack_start(lbl_info, False, False, 0)

        covers_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
        )
        box.pack_start(covers_box, True, True, 0)

        preview_area = Gtk.DrawingArea()
        self._configure_cover_canvas(preview_area, 240)
        draft_crop = list(original_crop)
        self._cover_canvas_crop_states[preview_area] = draft_crop
        covers_box.pack_start(preview_area, False, False, 0)

        gallery_overlay = Gtk.Overlay()
        covers_box.pack_start(gallery_overlay, True, True, 0)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_shadow_type(Gtk.ShadowType.IN)
        gallery_overlay.add(scrolled)

        iconview = Gtk.IconView()
        liststore_covers = Gtk.ListStore(
            GdkPixbuf.Pixbuf, str, str, str, str
        )
        iconview.set_model(liststore_covers)
        iconview.set_pixbuf_column(0)
        iconview.set_text_column(1)
        iconview.set_item_width(135)
        scrolled.add(iconview)

        empty_gallery_label = Gtk.Label(
            label=(
                "📋 Collez une ou plusieurs images ici (Ctrl+V)\n"
                "ou cliquez sur Rechercher ci-dessus"
            )
        )
        empty_gallery_label.set_justify(Gtk.Justification.CENTER)
        empty_gallery_label.set_halign(Gtk.Align.CENTER)
        empty_gallery_label.set_valign(Gtk.Align.CENTER)
        empty_gallery_label.set_line_wrap(True)
        empty_gallery_label.set_opacity(0.55)
        gallery_overlay.add_overlay(empty_gallery_label)

        def update_empty_gallery(*_args):
            empty_gallery_label.set_visible(len(liststore_covers) == 0)

        liststore_covers.connect("row-inserted", update_empty_gallery)
        liststore_covers.connect("row-deleted", update_empty_gallery)

        def remember_candidate(thumbnail, label, reference, source, pixbuf):
            candidate = next(
                (
                    item
                    for item in self.web_cover_candidates
                    if item["source"] == source
                    and item["reference"] == reference
                ),
                None,
            )
            if candidate is None:
                candidate = {
                    "thumbnail": thumbnail,
                    "label": label,
                    "reference": reference,
                    "source": source,
                    "pixbuf": pixbuf,
                    "applied_path": (
                        reference if source == "clipboard" else None
                    ),
                }
                self.web_cover_candidates.append(candidate)
            else:
                candidate["thumbnail"] = thumbnail
                candidate["label"] = label
                candidate["pixbuf"] = pixbuf
            return candidate

        def add_candidate_to_gallery(candidate):
            for row in liststore_covers:
                if (
                    row[2] == candidate["reference"]
                    and row[3] == candidate["source"]
                ):
                    return
            liststore_covers.append(
                [
                    candidate["thumbnail"],
                    candidate["label"],
                    candidate["reference"],
                    candidate["source"],
                    candidate["applied_path"] or "",
                ]
            )

        def open_google(_btn):
            q = urllib.parse.quote_plus(entry_q.get_text().strip() + " album cover")
            webbrowser.open("https://www.google.com" + f"/search?tbm=isch&q={q}")

        def do_search(_btn):
            q = entry_q.get_text().strip()
            if not q:
                return
            dialog_state["search_generation"] += 1
            generation = dialog_state["search_generation"]
            btn_search.set_sensitive(False)
            lbl_info.set_text("Recherche en cours...")

            def worker():
                try:
                    api_url = "https://itunes.apple.com" + f"/search?term={urllib.parse.quote_plus(q)}&entity=album&limit=12"
                    req = urllib.request.urlopen(api_url, timeout=8)
                    data = json.loads(req.read().decode("utf-8"))
                    results = data.get("results", [])
                    loaded = []
                    for item in results:
                        art_url = item.get("artworkUrl100", "")
                        if not art_url:
                            continue
                        hi_res_url = art_url.replace("100x100bb", "800x800bb")
                        title_lbl = f"{item.get('artistName', '')}\n{item.get('collectionName', '')}"
                        img_bytes = urllib.request.urlopen(art_url, timeout=5).read()
                        loader = GdkPixbuf.PixbufLoader()
                        loader.write(img_bytes)
                        loader.close()
                        pb = loader.get_pixbuf()
                        if pb is None:
                            continue
                        loaded.append((pb, title_lbl, hi_res_url, "itunes"))

                    def update_ui():
                        if (
                            dialog_state["closed"]
                            or generation != dialog_state["search_generation"]
                        ):
                            return False
                        for pb, t, u, source in loaded:
                            candidate = remember_candidate(
                                pb, t, u, source, pb
                            )
                            add_candidate_to_gallery(candidate)
                        lbl_info.set_text(
                            f"{len(loaded)} pochettes trouvées. "
                            "Sélectionnez une image pour la cadrer."
                            if loaded
                            else "Aucun résultat. Essayez Google Images ↗"
                        )
                        btn_search.set_sensitive(True)
                        return False

                    GLib.idle_add(update_ui)
                except Exception as err:
                    error_message = f"Erreur de recherche : {err}"

                    def show_search_error():
                        if (
                            dialog_state["closed"]
                            or generation != dialog_state["search_generation"]
                        ):
                            return False
                        lbl_info.set_text(error_message)
                        btn_search.set_sensitive(True)
                        return False

                    GLib.idle_add(show_search_error)

            threading.Thread(target=worker, daemon=True).start()

        def on_cover_selection_changed(view):
            selected = view.get_selected_items()
            if not selected:
                return
            tree_iter = liststore_covers.get_iter(selected[0])
            source = liststore_covers.get_value(tree_iter, 3)
            cover_ref = liststore_covers.get_value(tree_iter, 2)
            applied_path = liststore_covers.get_value(tree_iter, 4)
            matches_current_cover = (
                applied_path
                and self.current_cover_path
                and os.path.normcase(os.path.abspath(applied_path))
                == os.path.normcase(
                    os.path.abspath(self.current_cover_path)
                )
            )
            if source == "clipboard":
                pixbuf = clipboard_covers[cover_ref]
                selected_cover.update(
                    source="clipboard",
                    path=cover_ref,
                    url=None,
                )
            else:
                pixbuf = liststore_covers.get_value(tree_iter, 0)
                selected_cover.update(
                    source="itunes",
                    path=None,
                    url=cover_ref,
                )
            if matches_current_cover:
                self._set_cover_canvas_crop_state(
                    preview_area,
                    original_crop,
                )
            self._set_cover_canvas_pixbuf(
                preview_area,
                pixbuf,
                reset_crop=not matches_current_cover,
            )
            lbl_info.set_text(
                "Image sélectionnée. Glissez pour cadrer, molette pour zoomer."
            )

        def paste_clipboard_image(*_args):
            nonlocal clipboard_image_counter
            clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            pixbuf = clipboard.wait_for_image()
            if pixbuf is None:
                lbl_info.set_text(
                    "Aucune image dans le presse-papiers. Copiez une image "
                    "depuis Google Images puis réessayez."
                )
                return False
            clipboard_image_counter += 1
            dest_cover = os.path.join(
                self.temp_dir,
                f"clipboard_cover_{clipboard_image_counter}.png",
            )
            while os.path.exists(dest_cover):
                clipboard_image_counter += 1
                dest_cover = os.path.join(
                    self.temp_dir,
                    f"clipboard_cover_{clipboard_image_counter}.png",
                )
            try:
                pixbuf.savev(dest_cover, "png", [], [])
            except (GLib.Error, OSError, ValueError) as error:
                lbl_info.set_text(f"Impossible d'enregistrer l'image copiée : {error}")
                return False

            width = pixbuf.get_width()
            height = pixbuf.get_height()
            scale = min(100.0 / width, 100.0 / height, 1.0)
            thumbnail = pixbuf.scale_simple(
                max(1, int(round(width * scale))),
                max(1, int(round(height * scale))),
                GdkPixbuf.InterpType.BILINEAR,
            )
            if thumbnail is None:
                lbl_info.set_text("Impossible de créer la miniature de l'image copiée.")
                return False

            clipboard_covers[dest_cover] = pixbuf
            iconview.unselect_all()
            candidate = remember_candidate(
                thumbnail,
                "Image collée",
                dest_cover,
                "clipboard",
                pixbuf,
            )
            liststore_covers.insert(
                0,
                [
                    candidate["thumbnail"],
                    candidate["label"],
                    candidate["reference"],
                    candidate["source"],
                    candidate["applied_path"] or "",
                ],
            )
            pasted_path = Gtk.TreePath.new_from_indices([0])
            iconview.select_path(pasted_path)
            iconview.scroll_to_path(pasted_path, False, 0.0, 0.0)
            return True

        def on_dialog_key_press(_dialog, event):
            if (
                event.state & Gdk.ModifierType.CONTROL_MASK
                and event.keyval in (Gdk.KEY_v, Gdk.KEY_V)
            ):
                paste_clipboard_image()
                return True
            return False

        btn_google.connect("clicked", open_google)
        btn_search.connect("clicked", do_search)
        entry_q.connect("activate", do_search)
        entry_q.connect("key-press-event", on_dialog_key_press)
        btn_paste.connect("clicked", paste_clipboard_image)
        iconview.connect("selection-changed", on_cover_selection_changed)
        iconview.connect(
            "item-activated",
            lambda view, path: view.select_path(path),
        )
        dialog.connect("key-press-event", on_dialog_key_press)

        selected_candidate_index = None
        current_cover_path = (
            os.path.normcase(os.path.abspath(self.current_cover_path))
            if self.current_cover_path
            else None
        )
        for candidate in self.web_cover_candidates:
            if candidate["source"] == "clipboard":
                clipboard_covers[candidate["reference"]] = candidate["pixbuf"]
            candidate_iter = liststore_covers.append(
                [
                    candidate["thumbnail"],
                    candidate["label"],
                    candidate["reference"],
                    candidate["source"],
                    candidate["applied_path"] or "",
                ]
            )
            candidate_path = (
                candidate["reference"]
                if candidate["source"] == "clipboard"
                else candidate["applied_path"]
            )
            if (
                candidate_path
                and current_cover_path
                and os.path.normcase(os.path.abspath(candidate_path))
                == current_cover_path
            ):
                selected_candidate_index = liststore_covers.get_path(
                    candidate_iter
                )

        dialog.show_all()
        update_empty_gallery()
        if selected_candidate_index is not None:
            iconview.select_path(selected_candidate_index)
            iconview.scroll_to_path(
                selected_candidate_index, False, 0.0, 0.0
            )
        if default_query and not self.web_cover_candidates:
            do_search(None)

        response = dialog.run()
        dialog_state["closed"] = True
        dialog_state["search_generation"] += 1
        if response == Gtk.ResponseType.OK:
            if selected_cover["source"] == "clipboard":
                (
                    self.cover_crop_offset,
                    self.cover_crop_offset_y,
                    self.cover_zoom,
                ) = draft_crop
                self.update_cover_preview(
                    selected_cover["path"],
                    preserve_crop=True,
                )
            elif selected_cover["source"] == "itunes":
                dest_cover = os.path.join(self.temp_dir, "web_cover.jpg")
                try:
                    urllib.request.urlretrieve(
                        selected_cover["url"],
                        dest_cover,
                    )
                    for candidate in self.web_cover_candidates:
                        if candidate["source"] == "itunes":
                            candidate["applied_path"] = None
                            if candidate["reference"] == selected_cover["url"]:
                                candidate["applied_path"] = dest_cover
                    (
                        self.cover_crop_offset,
                        self.cover_crop_offset_y,
                        self.cover_zoom,
                    ) = draft_crop
                    self.update_cover_preview(
                        dest_cover,
                        preserve_crop=True,
                    )
                except Exception as error:
                    self.show_error(
                        f"Impossible de télécharger l'image : {error}"
                    )
        dialog.destroy()
        self._cover_canvas_pixbufs.pop(preview_area, None)
        self._cover_canvas_drag.pop(preview_area, None)
        self._cover_canvas_crop_states.pop(preview_area, None)

    # --- LECTURE AUDIO AVEC CURSEUR ANIMÉ ---
    def _stop_playback_timer(self):
        if self.playback_timer_id is not None:
            GLib.source_remove(self.playback_timer_id)
            self.playback_timer_id = None
        self.playback_timer_generation = None
        self.playback_position = None
        self.refresh_waveform_image()

    def _begin_audio_preview(self, mode):
        with self.preview_lock:
            self.preview_generation += 1
            self.active_preview_mode = mode
            return self.preview_generation

    def _preview_is_running(self):
        with self.preview_lock:
            return any(
                proc is not None and proc.poll() is None
                for proc in (self.preview_ffmpeg_process, self.preview_process)
            )

    def _finish_audio_preview_stop(self, generation, reset_controls, timer_generation):
        with self.preview_lock:
            is_current = generation == self.preview_generation
            clear_timer = (
                is_current
                or (
                    timer_generation is not None
                    and timer_generation == self.playback_timer_generation
                )
            )
        if clear_timer:
            self._stop_playback_timer()
        if reset_controls and is_current:
            self.btn_preview_audio.set_label("▶ Début (8s)")
            self.btn_preview_end.set_label("▶ Fin (5s)")
            self.btn_preview_cursor.set_label("▶")
        return False

    def stop_audio_preview(self, generation=None, reset_controls=True):
        with self.preview_lock:
            if generation is not None and generation != self.preview_generation:
                return self.preview_generation
            self.preview_generation += 1
            current_generation = self.preview_generation
            timer_generation = self.playback_timer_generation
            if (
                self.active_preview_mode == "cursor"
                and self.playback_started_at is not None
                and self.playback_start_position is not None
                and self.playback_end_position is not None
            ):
                stopped_position = min(
                    self.playback_end_position,
                    self.playback_start_position
                    + max(0.0, time.monotonic() - self.playback_started_at),
                )
            else:
                stopped_position = None
            self.active_preview_mode = None
            self.playback_started_at = None
            self.playback_start_position = None
            self.playback_end_position = None
            ffmpeg_process = self.preview_ffmpeg_process
            player_process = self.preview_process
            temp_file = self.preview_temp_file
            self.preview_ffmpeg_process = None
            self.preview_process = None
            self.preview_temp_file = None

        if stopped_position is not None:
            self.last_wave_click_time = stopped_position
        self._terminate_process_group(ffmpeg_process)
        self._terminate_process_group(player_process)
        if temp_file and os.path.exists(temp_file):
            try:
                os.remove(temp_file)
            except OSError:
                pass
        GLib.idle_add(
            self._finish_audio_preview_stop,
            current_generation,
            reset_controls,
            timer_generation,
        )
        return current_generation

    def on_preview_audio_clicked(self, widget, mode="start"):
        if not self.current_target_file:
            return

        preview_running = self._preview_is_running()
        if preview_running and (widget is None or self.active_preview_mode == mode):
            self.stop_audio_preview()
            return

        if mode == "cursor":
            play_start = self.last_wave_click_time if self.last_wave_click_time is not None else 0.0
            play_end = self.total_duration
        else:
            selection = self.treeview.get_selection()
            _, paths = selection.get_selected_rows()
            if len(paths) != 1:
                if preview_running:
                    self.stop_audio_preview()
                return
            idx = int(paths[0].to_string())
            start, end, _, _ = self.detected_segments[idx]
            if mode == "start":
                play_start = start
                play_end = min(end, start + 8.0)
            else:
                play_start = max(start, end - 5.0)
                play_end = end

        if play_end <= play_start:
            if preview_running:
                self.stop_audio_preview()
            return

        self.stop_audio_preview(reset_controls=False)

        duration = play_end - play_start
        generation = self._begin_audio_preview(mode)
        if mode == "cursor":
            self.btn_preview_cursor.set_label("■")
        elif mode == "start":
            self.btn_preview_audio.set_label("■")
        else:
            self.btn_preview_end.set_label("■")
        preview_filter = self._get_preview_af_filter()
        threading.Thread(
            target=self._run_audio_preview,
            args=(
                play_start,
                duration,
                generation,
                mode == "cursor",
                preview_filter,
            ),
            daemon=True,
        ).start()

    def _start_streaming_preview_segment(
        self,
        start,
        duration,
        generation,
        ffmpeg_bin,
        track_position=False,
        preview_filter="",
    ):
        ffmpeg_path = shutil.which(ffmpeg_bin) or ffmpeg_bin
        ffplay_name = "ffplay.exe" if platform.system() == "Windows" else "ffplay"
        ffplay_path = os.path.join(os.path.dirname(os.path.abspath(ffmpeg_path)), ffplay_name)
        ffplay_available = os.path.isfile(ffplay_path) and (
            platform.system() == "Windows" or os.access(ffplay_path, os.X_OK)
        )

        with self.preview_lock:
            if generation != self.preview_generation:
                return None, None, None

            ffmpeg_process = None
            if ffplay_available:
                ffplay_cmd = [
                    ffplay_path,
                    "-nodisp",
                    "-autoexit",
                    "-loglevel",
                    "error",
                    "-ss",
                    str(start),
                    "-t",
                    str(duration),
                ]
                if preview_filter:
                    ffplay_cmd.extend(["-af", preview_filter])
                ffplay_cmd.append(self.current_target_file)
                player_process = subprocess.Popen(
                    ffplay_cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=(platform.system() != "Windows"),
                )
            else:
                player_options = [
                    ("paplay", ["-"]),
                    ("aplay", ["-q", "-"]),
                ]
                player_cmd = next(
                    (
                        [cmd_name, *args]
                        for cmd_name, args in player_options
                        if shutil.which(cmd_name)
                    ),
                    None,
                )
                if not player_cmd:
                    raise RuntimeError(
                        "Aucun lecteur audio CLI (ffplay, paplay ou aplay) détecté."
                    )

                ffmpeg_cmd = [
                    ffmpeg_bin,
                    "-v",
                    "error",
                    "-ss",
                    str(start),
                    "-i",
                    self.current_target_file,
                    "-t",
                    str(duration),
                    "-vn",
                ]
                if preview_filter:
                    ffmpeg_cmd.extend(["-af", preview_filter])
                ffmpeg_cmd.extend(["-ac", "2", "-ar", "44100", "-f", "wav", "-"])
                ffmpeg_process = subprocess.Popen(
                    ffmpeg_cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    start_new_session=(platform.system() != "Windows"),
                )
                self.preview_ffmpeg_process = ffmpeg_process
                try:
                    player_process = subprocess.Popen(
                        player_cmd,
                        stdin=ffmpeg_process.stdout,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=(platform.system() != "Windows"),
                    )
                except Exception:
                    self.preview_ffmpeg_process = None
                    self._terminate_process_group(ffmpeg_process)
                    raise
                ffmpeg_process.stdout.close()

            self.preview_ffmpeg_process = ffmpeg_process
            self.preview_process = player_process
            started_at = time.monotonic()
            if track_position:
                self.playback_started_at = started_at
                self.playback_start_position = start
                self.playback_end_position = start + duration
            return player_process, ffmpeg_process, started_at

    def on_transition_preview_clicked(self):
        if not self.current_target_file:
            return

        _, paths = self.treeview.get_selection().get_selected_rows()
        if len(paths) != 1:
            return
        selected_idx = int(paths[0].to_string())
        if not 0 <= selected_idx < len(self.detected_segments):
            return

        segment = self.detected_segments[selected_idx]
        start, end = segment[0], segment[1]
        segment_duration = max(0.0, end - start)
        if selected_idx + 1 < len(self.detected_segments):
            next_segment = self.detected_segments[selected_idx + 1]
            next_start, next_end = next_segment[0], next_segment[1]
            next_duration = max(0.0, next_end - next_start)
            preview_segments = [
                (max(start, end - 4.0), min(4.0, segment_duration)),
                (next_start, min(4.0, next_duration)),
            ]
        else:
            preview_segments = [
                (max(start, end - 5.0), min(5.0, segment_duration)),
            ]
        preview_segments = [
            (segment_start, duration)
            for segment_start, duration in preview_segments
            if duration > 0
        ]
        if not preview_segments:
            return

        self.stop_audio_preview(reset_controls=False)
        generation = self._begin_audio_preview("transition")
        preview_filter = self._get_preview_af_filter()
        threading.Thread(
            target=self._run_transition_audio_preview,
            args=(preview_segments, generation, preview_filter),
            daemon=True,
        ).start()

    def _run_transition_audio_preview(
        self, segments, generation, preview_filter=""
    ):
        try:
            ffmpeg_bin, _ = self.ensure_ffmpeg()
            for start, duration in segments:
                with self.preview_lock:
                    if generation != self.preview_generation:
                        return
                player_process, ffmpeg_process, _ = self._start_streaming_preview_segment(
                    start,
                    duration,
                    generation,
                    ffmpeg_bin,
                    preview_filter=preview_filter,
                )
                if player_process is None:
                    return

                player_process.wait()
                if ffmpeg_process is not None:
                    ffmpeg_process.wait()

                with self.preview_lock:
                    is_current = generation == self.preview_generation
                if not is_current:
                    return
                if player_process.returncode != 0:
                    raise RuntimeError(
                        f"Le lecteur audio s'est arrêté (code {player_process.returncode})."
                    )
                if ffmpeg_process is not None and ffmpeg_process.returncode != 0:
                    raise RuntimeError(
                        f"FFmpeg a interrompu le flux audio (code {ffmpeg_process.returncode})."
                    )
        except Exception as e:
            with self.preview_lock:
                is_current = generation == self.preview_generation
            if is_current:
                self.show_error(f"Erreur de pré-écoute : {e}")
        finally:
            self.stop_audio_preview(generation)

    def _run_audio_preview(
        self, start, duration, generation, continuous=False, preview_filter=""
    ):
        try:
            ffmpeg_bin, _ = self.ensure_ffmpeg()
            ffmpeg_process = None
            if continuous:
                player_process, ffmpeg_process, t0 = self._start_streaming_preview_segment(
                    start,
                    duration,
                    generation,
                    ffmpeg_bin,
                    track_position=True,
                    preview_filter=preview_filter,
                )
                if player_process is None:
                    return
            else:
                fd, tmp_wav = tempfile.mkstemp(prefix="preview_", suffix=".wav", dir=self.temp_dir)
                os.close(fd)
                with self.preview_lock:
                    if generation != self.preview_generation:
                        stale_temp = tmp_wav
                    else:
                        stale_temp = None
                        self.preview_temp_file = tmp_wav
                if stale_temp:
                    os.remove(stale_temp)
                    return

                with self.preview_lock:
                    if generation != self.preview_generation:
                        return
                    ffmpeg_cmd = [
                        ffmpeg_bin,
                        "-y",
                        "-v",
                        "error",
                        "-ss",
                        str(start),
                        "-t",
                        str(duration),
                        "-i",
                        self.current_target_file,
                        "-vn",
                    ]
                    if preview_filter:
                        ffmpeg_cmd.extend(["-af", preview_filter])
                    ffmpeg_cmd.extend(["-ac", "2", "-ar", "44100", tmp_wav])
                    ffmpeg_process = subprocess.Popen(
                        ffmpeg_cmd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=(platform.system() != "Windows"),
                    )
                    self.preview_ffmpeg_process = ffmpeg_process
                ffmpeg_process.wait()
                with self.preview_lock:
                    if generation != self.preview_generation:
                        return
                    self.preview_ffmpeg_process = None
                if ffmpeg_process.returncode != 0:
                    raise RuntimeError("Impossible de préparer l'extrait audio.")
                player_options = [
                    ("paplay", [tmp_wav]),
                    ("aplay", ["-q", tmp_wav]),
                    ("ffplay", ["-nodisp", "-autoexit", "-loglevel", "quiet", tmp_wav]),
                ]
                player_cmd = next(
                    ([cmd_name, *args] for cmd_name, args in player_options if shutil.which(cmd_name)),
                    None,
                )
                if not player_cmd:
                    raise RuntimeError("Aucun lecteur audio CLI (paplay/aplay/ffplay) détecté.")
                with self.preview_lock:
                    if generation != self.preview_generation:
                        return
                    player_process = subprocess.Popen(
                        player_cmd,
                        start_new_session=(platform.system() != "Windows"),
                    )
                    self.preview_process = player_process
                    t0 = time.monotonic()
                    self.playback_started_at = t0
                    self.playback_start_position = start
                    self.playback_end_position = start + duration

            def tick_cursor():
                with self.preview_lock:
                    player_process = self.preview_process
                    is_current = generation == self.preview_generation
                    active_mode = self.active_preview_mode
                if not is_current:
                    if self.playback_timer_generation == generation:
                        self.playback_timer_id = None
                        self.playback_timer_generation = None
                    return False
                elapsed_position = min(start + duration, start + time.monotonic() - t0)
                if player_process is None or player_process.poll() is not None:
                    if active_mode == "cursor":
                        self.last_wave_click_time = elapsed_position
                    self.playback_timer_id = None
                    self.playback_timer_generation = None
                    self.playback_position = None
                    self.refresh_waveform_image()
                    return False
                self.playback_position = elapsed_position
                if active_mode == "cursor":
                    self.last_wave_click_time = elapsed_position
                if continuous and self.wave_zoom > 1.0 and self.total_duration > 0:
                    view_start, view_end = self._get_visible_time_range()
                    visible_duration = view_end - view_start
                    if elapsed_position > view_start + visible_duration * 0.8:
                        scrollable = max(0.0, self.total_duration - visible_duration)
                        target_start = elapsed_position - visible_duration * 0.8
                        self.wave_offset = (
                            min(1.0, max(0.0, target_start / scrollable))
                            if scrollable > 0
                            else 0.0
                        )
                self.refresh_waveform_image()
                return True

            def start_anim():
                with self.preview_lock:
                    if generation != self.preview_generation:
                        return
                if self.playback_timer_id is not None:
                    GLib.source_remove(self.playback_timer_id)
                self.playback_position = start
                if continuous:
                    self.last_wave_click_time = start
                self.playback_timer_id = GLib.timeout_add(40, tick_cursor)
                self.playback_timer_generation = generation

            GLib.idle_add(start_anim)
            player_process.wait()
            if continuous and ffmpeg_process is not None:
                ffmpeg_process.wait()
                with self.preview_lock:
                    is_current = generation == self.preview_generation
                if is_current and ffmpeg_process.returncode != 0:
                    raise RuntimeError(
                        f"FFmpeg a interrompu le flux audio (code {ffmpeg_process.returncode})."
                    )
        except Exception as e:
            with self.preview_lock:
                is_current = generation == self.preview_generation
            if is_current:
                self.show_error(f"Erreur de pré-écoute : {e}")
        finally:
            self.stop_audio_preview(generation)

    # --- ÉDITION DIRECTE DES TEMPS, SCISSION & TABLEAU ---
    def parse_time(self, time_str):
        parts = [p.strip() for p in time_str.strip().split(":")]
        if not all(p.isdigit() for p in parts) or len(parts) not in (2, 3):
            raise ValueError("Format attendu : MM:SS ou HH:MM:SS")
        if len(parts) == 2:
            if int(parts[1]) >= 60:
                raise ValueError("Les secondes doivent être comprises entre 00 et 59.")
            return int(parts[0]) * 60 + int(parts[1])
        if int(parts[1]) >= 60 or int(parts[2]) >= 60:
            raise ValueError("Les minutes et les secondes doivent être comprises entre 00 et 59.")
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])

    def on_time_edited(self, widget, path, new_text, col_id):
        idx = int(path)
        start, end, title, enabled = self.detected_segments[idx]
        try:
            val = float(self.parse_time(new_text))
        except ValueError as e:
            self.show_error(str(e))
            return
        max_dur = self.total_duration if self.total_duration > 0 else end + 3600.0
        if col_id == 3:
            if val < 0 or val >= end - 1.0:
                self.show_error("Le début doit être inférieur à la fin de la piste.")
                return
            start = val
        elif col_id == 4:
            if val <= start + 1.0 or val > max_dur:
                self.show_error(f"La fin doit être comprise entre le début et {self.format_time(max_dur)}.")
                return
            end = val
        self.save_undo_state()
        self.detected_segments[idx] = (start, end, title, enabled)
        self.liststore[idx][3] = self.format_time(start)
        self.liststore[idx][4] = self.format_time(end)
        self.liststore[idx][5] = self.format_time(end - start)
        self.refresh_waveform_image()

    def nudge_time(self, edge, delta):
        _, paths = self.treeview.get_selection().get_selected_rows()
        if len(paths) != 1:
            return
        idx = int(paths[0].to_string())
        self.save_undo_state()
        start, end, title, enabled = self.detected_segments[idx]
        if edge == "start":
            new_start = max(0.0, min(end - 2.0, start + delta))
            self.detected_segments[idx] = (new_start, end, title, enabled)
            self.liststore[idx][3] = self.format_time(new_start)
            self.liststore[idx][5] = self.format_time(end - new_start)
            self.refresh_waveform_image()
        else:
            max_end = self.total_duration if self.total_duration > 0 else end + 60.0
            new_end = max(start + 2.0, min(max_end, end + delta))
            self.detected_segments[idx] = (start, new_end, title, enabled)
            self.liststore[idx][4] = self.format_time(new_end)
            self.liststore[idx][5] = self.format_time(new_end - start)
            self.refresh_waveform_image()

    def on_split_clicked(self, widget):
        _, paths = self.treeview.get_selection().get_selected_rows()
        if len(paths) != 1:
            return
        idx = int(paths[0].to_string())
        start, end, title, enabled = self.detected_segments[idx]
        if (end - start) < 6.0:
            self.show_error("Cette piste est trop courte pour être scindée.")
            return
        if (
            self.last_wave_click_time is not None
            and start + 1.0 < self.last_wave_click_time < end - 1.0
        ):
            mid_default = self.last_wave_click_time
        else:
            mid_default = (start + end) / 2.0
        dialog = Gtk.Dialog(title="Scinder la piste en deux", transient_for=self, flags=0)
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, "Scinder ici", Gtk.ResponseType.OK)
        dialog.set_default_size(430, 210)
        box = dialog.get_content_area()
        box.set_spacing(10)
        box.set_border_width(14)
        lbl = Gtk.Label(label=f"Piste : {title}\nIntervalle : {self.format_time(start)} → {self.format_time(end)} (Durée : {self.format_time(end - start)})", xalign=0)
        box.pack_start(lbl, False, False, 0)
        hbox_input = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.pack_start(hbox_input, False, False, 0)
        hbox_input.pack_start(Gtk.Label(label="Point de coupe (MM:SS ou HH:MM:SS) :"), False, False, 0)
        entry_cut = Gtk.Entry()
        entry_cut.set_text(self.format_time(mid_default))
        entry_cut.set_width_chars(10)
        hbox_input.pack_start(entry_cut, False, False, 0)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, start + 2.0, end - 2.0, 1.0)
        scale.set_value(mid_default)
        scale.set_draw_value(False)
        box.pack_start(scale, False, False, 0)
        scale.connect("value-changed", lambda sc: entry_cut.set_text(self.format_time(sc.get_value())))
        entry_cut.connect("activate", lambda e: dialog.response(Gtk.ResponseType.OK))

        hbox_listen = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.pack_start(hbox_listen, False, False, 4)
        btn_before = Gtk.Button(label="▶ Écouter avant (5s)")
        btn_after = Gtk.Button(label="▶ Écouter après (5s)")
        btn_stop_split = Gtk.Button(label="■")

        def play_split_snippet(mode):
            if not self.current_target_file:
                return
            self.stop_audio_preview()
            try:
                cut_val = float(self.parse_time(entry_cut.get_text()))
            except ValueError:
                return
            dur = min(5.0, cut_val - start) if mode == "before" else min(5.0, end - cut_val)
            p_start = max(start, cut_val - dur) if mode == "before" else cut_val
            if dur > 0.2:
                generation = self.stop_audio_preview()
                preview_filter = self._get_preview_af_filter()
                threading.Thread(
                    target=self._run_audio_preview,
                    args=(p_start, dur, generation, False, preview_filter),
                    daemon=True,
                ).start()

        btn_before.connect("clicked", lambda b: play_split_snippet("before"))
        btn_after.connect("clicked", lambda b: play_split_snippet("after"))
        btn_stop_split.connect("clicked", lambda b: self.stop_audio_preview())
        hbox_listen.pack_start(btn_before, False, False, 0)
        hbox_listen.pack_start(btn_after, False, False, 0)
        hbox_listen.pack_end(btn_stop_split, False, False, 0)

        dialog.show_all()
        resp = dialog.run()
        self.stop_audio_preview()
        if resp == Gtk.ResponseType.OK:
            try:
                cut_sec = float(self.parse_time(entry_cut.get_text()))
                if not (start + 1.0 < cut_sec < end - 1.0):
                    raise ValueError("Le point de coupe doit être situé à l'intérieur de la piste.")
                self.save_undo_state()
                clean_base = re.sub(r"^\d+\s*-\s*", "", title).strip()
                clean_base = re.sub(r"(?:\s*\(Partie\s*\d+\))+", "", clean_base).strip()
                if re.match(r"^Piste\s*\d+$", clean_base, re.IGNORECASE):
                    part1 = (start, cut_sec, f"Piste {idx+1:02d}", enabled)
                    part2 = (cut_sec, end, f"Piste {idx+2:02d}", enabled)
                else:
                    part1 = (start, cut_sec, f"{idx+1:02d} - {clean_base} (Partie 1)", enabled)
                    part2 = (cut_sec, end, f"{idx+2:02d} - {clean_base} (Partie 2)", enabled)
                new_list = self.detected_segments[:idx] + [part1, part2] + self.detected_segments[idx+1:]
                self.detected_segments = self._renumber_segments(new_list)
                self._populate_tree(self.detected_segments, self.total_duration)
                self.set_buttons_sensitive(True)
            except ValueError as err:
                self.show_error(str(err))
        dialog.destroy()

    def _split_segment_at_time(self, idx, cut_time):
        start, end, title, enabled = self.detected_segments[idx]
        if not (start + 0.5 < cut_time < end - 0.5):
            return False

        self.save_undo_state()
        clean_base = re.sub(r"^\d+\s*-\s*", "", title).strip()
        clean_base = re.sub(r"(?:\s*\(Partie\s*\d+\))+", "", clean_base).strip()
        if re.match(r"^Piste\s*\d+$", clean_base, re.IGNORECASE):
            part1 = (start, cut_time, f"Piste {idx+1:02d}", enabled)
            part2 = (cut_time, end, f"Piste {idx+2:02d}", enabled)
        else:
            part1 = (start, cut_time, f"{idx+1:02d} - {clean_base} (Partie 1)", enabled)
            part2 = (cut_time, end, f"{idx+2:02d} - {clean_base} (Partie 2)", enabled)
        new_list = self.detected_segments[:idx] + [part1, part2] + self.detected_segments[idx+1:]
        self.detected_segments = self._renumber_segments(new_list)
        self.selected_track_idx = idx
        self._populate_tree(self.detected_segments, self.total_duration)
        self.set_buttons_sensitive(True)
        return True

    def _parse_tracklist_timestamp(self, value):
        parts = [int(part) for part in value.split(":")]
        if len(parts) == 2:
            minutes, seconds = parts
            if seconds >= 60:
                return None
            return float(minutes * 60 + seconds)
        if len(parts) == 3:
            hours, minutes, seconds = parts
            if minutes >= 60 or seconds >= 60:
                return None
            return float(hours * 3600 + minutes * 60 + seconds)
        return None

    def _clean_setlist_ui_line(self, line):
        line = re.sub(
            r"\s*(?:[-–—|:]\s*)?play video\s*$",
            "",
            line,
            flags=re.IGNORECASE,
        )
        if line.strip().casefold() in {
            "play video",
            "play",
            "view more set times",
            "share setlist",
            "edit setlist",
            "setlist",
        }:
            return ""
        return line

    def _clean_setlist_ui_text(self, text):
        numbered_line = re.compile(r"^\s*\d{1,3}\s*[.)-]\s+")
        lines = []
        for line in text.splitlines():
            cleaned_line = self._clean_setlist_ui_line(line).strip()
            if cleaned_line or not line.strip():
                lines.append(cleaned_line)

        if sum(bool(numbered_line.match(line)) for line in lines) >= 2:
            grouped_lines = []
            started_tracks = False
            for line in lines:
                if not line or re.match(
                    r"^\s*note\s*:",
                    line,
                    re.IGNORECASE,
                ):
                    continue
                if numbered_line.match(line):
                    grouped_lines.append(line)
                    started_tracks = True
                elif started_tracks:
                    grouped_lines[-1] = f"{grouped_lines[-1]} {line}".strip()
            lines = grouped_lines
        else:
            grouped_lines = []
            for line in lines:
                if (
                    line
                    and re.fullmatch(r"\([^()]+\)", line)
                    and grouped_lines
                    and grouped_lines[-1]
                ):
                    grouped_lines[-1] = (
                        f"{grouped_lines[-1]} {line}"
                    ).strip()
                else:
                    grouped_lines.append(line)
            lines = grouped_lines

        cleaned_text = "\n".join(lines)
        if text.endswith(("\n", "\r")) and lines:
            cleaned_text += "\n"
        return cleaned_text

    def _clean_pasted_tracklist_buffer(self, textview):
        buffer = textview.get_buffer()
        start = buffer.get_start_iter()
        end = buffer.get_end_iter()
        text = buffer.get_text(start, end, True)
        cleaned_text = self._clean_setlist_ui_text(text)
        if cleaned_text != text:
            buffer.set_text(cleaned_text)
        start = buffer.get_start_iter()
        buffer.place_cursor(start)
        textview.scroll_to_iter(start, 0.0, False, 0.0, 0.0)
        return False

    def _clean_tracklist_title(self, line, timestamp_match=None):
        if timestamp_match:
            line = timestamp_match.group("title")
        line = self._clean_setlist_ui_line(line)

        line = re.sub(
            r"^\s*(?:encore|tracklist|setlist|set\s+\d+)\s*:\s*",
            "",
            line,
            flags=re.IGNORECASE,
        )
        line = re.sub(
            r"^\s*(?:#\s*\d{1,3}\s*|\d{1,3}\s*[.)-]\s*)",
            "",
            line,
        )
        line = re.sub(
            r"\s*[\[(]\s*\d+:\d{2}(?::\d{2})?\s*[\])]\s*$",
            "",
            line,
        )
        line = re.sub(r"\b\d+:\d{2}(?::\d{2})?\b", "", line)
        line = re.sub(
            r"\s*[\[(]\s*(?:official\s+video|hd|live)\s*[\])]",
            "",
            line,
            flags=re.IGNORECASE,
        )
        line = re.sub(r"\bsong\s+played\s+from\s+tape\b", "", line, flags=re.IGNORECASE)
        title = re.sub(r"[\s\-–—|:]+$", "", line).strip(" \t-–—|:")
        return self._clean_setlist_ui_line(title).strip(" \t-–—|:()[]")

    def _fetch_setlist_fm_page(self, url):
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml",
            },
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            page_bytes = response.read()
            charset = response.headers.get_content_charset() or "utf-8"
        try:
            return page_bytes.decode(charset, errors="replace")
        except LookupError:
            return page_bytes.decode("utf-8", errors="replace")

    @staticmethod
    def _format_setlist_fm_date(value):
        value = " ".join(value.split())
        if not value:
            return ""
        try:
            parsed = datetime.datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )
            return parsed.strftime("%d/%m/%Y")
        except ValueError:
            pass
        for date_format in (
            "%d/%m/%Y",
            "%d %b %Y",
            "%d %B %Y",
            "%a, %d %b %Y",
            "%B %d, %Y",
            "%b %d, %Y",
            "%B %d %Y",
            "%b %d %Y",
        ):
            try:
                return datetime.datetime.strptime(value, date_format).strftime(
                    "%d/%m/%Y"
                )
            except ValueError:
                continue
        return value

    def _parse_setlist_fm_search_results(self, page_html):
        parser = _SetlistFmDocumentParser()
        parser.feed(page_html)
        results = []
        seen_urls = set()
        date_pattern = re.compile(
            r"\b\d{4}-\d{2}-\d{2}\b"
            r"|\b\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]+\s+\d{4}\b"
            r"|\b[A-Za-z]+\s+\d{1,2},?\s+\d{4}\b",
            re.IGNORECASE,
        )
        ignored_classes = {
            "comment",
            "songcomment",
            "songinfo",
            "setlistcomment",
            "setlistinfo",
        }

        for node, ancestors in parser.iter_nodes():
            if node["tag"] != "a":
                continue
            href = node["attrs"].get("href", "").strip()
            if not href:
                continue
            setlist_url = urllib.parse.urljoin("https://setlist.fm", href)
            parsed_url = urllib.parse.urlsplit(setlist_url)
            if (
                parsed_url.hostname is None
                or not (
                    parsed_url.hostname.lower() == "setlist.fm"
                    or parsed_url.hostname.lower().endswith(".setlist.fm")
                )
                or not parsed_url.path.startswith("/setlist/")
            ):
                continue
            setlist_url = urllib.parse.urlunsplit(
                (
                    parsed_url.scheme,
                    parsed_url.netloc,
                    parsed_url.path,
                    "",
                    "",
                )
            )
            if setlist_url in seen_urls:
                continue

            anchor_text = " ".join(parser.node_text(node).split())
            row = node
            for ancestor in reversed(ancestors):
                classes = ancestor["attrs"].get("class", "").lower().split()
                if (
                    any("setlistpreview" in name for name in classes)
                    or ancestor["tag"] == "article"
                    or (
                        ancestor["tag"] == "li"
                        and len(parser.node_text(ancestor)) < 1000
                    )
                ):
                    row = ancestor
                    break
            if row is node and ancestors:
                row = ancestors[-1]

            row_text = " ".join(
                parser.node_text(row, ignored_classes).split()
            )
            descendants = [
                (child, parents)
                for child, parents in parser.iter_nodes(row)
            ]
            venue = ""
            artist = ""
            raw_date = ""
            song_count = None
            for child, _ in descendants:
                attrs = child["attrs"]
                classes = attrs.get("class", "").lower().split()
                child_text = " ".join(
                    parser.node_text(child, ignored_classes).split()
                )
                child_url = urllib.parse.urlsplit(
                    urllib.parse.urljoin(
                        "https://www.setlist.fm/",
                        attrs.get("href", ""),
                    )
                )
                if (
                    child["tag"] == "a"
                    and child_url.path.startswith(("/venue/", "/festival/"))
                    and child_text
                    and not venue
                ):
                    venue = child_text
                if (
                    any(name in classes for name in ("artistname", "bandname"))
                    and child_text
                    and not artist
                ):
                    artist = child_text
                if child["tag"] == "time" and not raw_date:
                    raw_date = attrs.get("datetime", "") or child_text
                if (
                    any("date" in name.lower() for name in classes)
                    and child_text
                    and not raw_date
                ):
                    raw_date = attrs.get("datetime", "") or child_text
                if any("songcount" in name.lower() for name in classes):
                    count_match = re.search(r"\d+", child_text)
                    if count_match:
                        song_count = int(count_match.group())

            if song_count is None:
                song_count = sum(
                    1
                    for child, _ in descendants
                    if "songlabel"
                    in {
                        name.lower()
                        for name in child["attrs"].get("class", "").split()
                    }
                    and parser.node_text(child, ignored_classes).strip()
                ) or None

            if not raw_date:
                date_match = date_pattern.search(row_text)
                if date_match:
                    raw_date = date_match.group()
            date_label = self._format_setlist_fm_date(raw_date)
            if not venue:
                venue_match = re.search(
                    r"\bat\s+(.+?)(?=,\s*(?:\d{1,2}\s+)?[A-Za-z]+\s+\d{4}\b|$)",
                    anchor_text,
                    re.IGNORECASE,
                )
                if venue_match:
                    venue = venue_match.group(1).strip(" ,—-")
            if not artist:
                artist_match = re.split(
                    r"\s+(?:setlist|set\s+list)\b",
                    anchor_text,
                    maxsplit=1,
                    flags=re.IGNORECASE,
                )
                artist = artist_match[0].strip() if artist_match else ""
            if song_count is None:
                count_match = re.search(
                    r"\b(\d+)\s+(?:songs?|tracks?|titres)\b",
                    row_text,
                    re.IGNORECASE,
                )
                if count_match:
                    song_count = int(count_match.group(1))

            location = venue or artist or anchor_text or "Concert"
            label = f"{date_label} — {location}" if date_label else location
            if song_count is not None:
                label += f" ({song_count} titres)"
            results.append((setlist_url, label))
            seen_urls.add(setlist_url)
            if len(results) >= 10:
                break
        return results

    def _parse_setlist_fm_songs(self, page_html):
        parser = _SetlistFmDocumentParser()
        parser.feed(page_html)
        songs = []
        ignored_classes = {
            "comment",
            "songcomment",
            "songinfo",
            "setlistcomment",
            "setlistinfo",
            "playvideo",
            "play-video",
            "playvideobutton",
        }

        def append_song(raw_title):
            title = self._clean_tracklist_title(
                " ".join(raw_title.split())
            )
            title = re.sub(
                r"\s*[\[(]\s*(?:taped|snippet|partial|technical comment)"
                r"[^\])]*[\])]\s*$",
                "",
                title,
                flags=re.IGNORECASE,
            ).strip()
            if not title or re.fullmatch(
                r"encore(?:\s+\d+)?", title, re.IGNORECASE
            ):
                return
            if re.match(
                r"^(?:taped|snippet|partial|technical comment|comment)\b",
                title,
                re.IGNORECASE,
            ):
                return
            songs.append(title)

        for node, ancestors in parser.iter_nodes():
            classes = set(node["attrs"].get("class", "").lower().split())
            if "songlabel" not in classes:
                continue
            if any(
                "songlabel" in ancestor["attrs"].get("class", "").lower().split()
                for ancestor in ancestors
            ):
                continue
            append_song(parser.node_text(node, ignored_classes))

        if not songs:
            list_item_classes = {
                "song",
                "songitem",
                "song-list-item",
                "setlistsong",
                "setlistsongitem",
                "setlistlistitem",
            }
            for node, _ in parser.iter_nodes():
                classes = {
                    name.lower()
                    for name in node["attrs"].get("class", "").split()
                }
                if (
                    node["tag"] in {"li", "div"}
                    and (
                        classes.intersection(list_item_classes)
                        or any(
                            name.startswith(
                                ("songitem", "setlistlistitem", "setlistsong")
                            )
                            for name in classes
                        )
                    )
                ):
                    append_song(parser.node_text(node, ignored_classes))
        return songs

    def on_paste_list_clicked(self, widget):
        if not self.detected_segments:
            return
        dialog = Gtk.Dialog(title="Coller une liste de titres (Tracklist)", transient_for=self, flags=0)
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, "Appliquer", Gtk.ResponseType.OK)
        dialog.set_default_size(560, 440)
        box = dialog.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)
        box.pack_start(
            Gtk.Label(
                label=(
                    "Collez une tracklist (avec minutages pour recréer les pistes, "
                    f"sinon titres seuls — {len(self.detected_segments)} pistes actuelles) :"
                ),
                xalign=0,
            ),
            False,
            False,
            0,
        )

        artist = self.entry_artist.get_text().strip()
        year = self.entry_year.get_text().strip()
        album = self.entry_album.get_text().strip()
        default_query = (
            f"{artist} {year}".strip()
            if year
            else f"{artist} {album}".strip()
        )
        search_entry = Gtk.Entry()
        search_entry.set_text(default_query)
        search_entry.set_placeholder_text(
            "Artiste, lieu ou année (ex. Gregory Porter 2026)..."
        )
        search_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        search_row.pack_start(search_entry, True, True, 0)
        search_button = Gtk.Button(label="🔍 Chercher")
        search_button.get_style_context().add_class("suggested-action")
        search_row.pack_start(search_button, False, False, 0)
        browser_button = Gtk.Button(label="Setlist.fm ↗")
        search_row.pack_start(browser_button, False, False, 0)
        box.pack_start(search_row, False, False, 0)

        results_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        results_combo = Gtk.ComboBoxText()
        results_combo.set_hexpand(True)
        results_combo.set_no_show_all(True)
        results_row.pack_start(results_combo, True, True, 0)
        status_label = Gtk.Label(label="", xalign=0)
        status_label.set_ellipsize(Pango.EllipsizeMode.END)
        results_row.pack_start(status_label, True, True, 0)
        box.pack_start(results_row, False, False, 0)

        async_state = {
            "closed": False,
            "search_generation": 0,
            "load_generation": 0,
        }

        def make_search_url(query):
            return (
                "https://www.setlist.fm/search?query="
                + urllib.parse.quote_plus(query)
            )

        def show_search_results(generation, results, message):
            if (
                async_state["closed"]
                or generation != async_state["search_generation"]
            ):
                return False
            search_button.set_sensitive(True)
            results_combo.remove_all()
            if results:
                results_combo.set_no_show_all(False)
                for setlist_url, label in results:
                    results_combo.append(setlist_url, label)
                results_combo.show()
                status_label.set_text(
                    f"{len(results)} concert(s) trouvé(s). Sélectionnez-en un."
                )
            else:
                results_combo.set_no_show_all(True)
                results_combo.hide()
                status_label.set_text(message)
            return False

        def search_setlists(_widget=None):
            query = search_entry.get_text().strip()
            if not query:
                status_label.set_text("Saisissez un artiste, un lieu ou une année.")
                return
            async_state["search_generation"] += 1
            generation = async_state["search_generation"]
            async_state["load_generation"] += 1
            results_combo.remove_all()
            results_combo.hide()
            results_combo.set_no_show_all(True)
            status_label.set_text("Recherche de concerts sur Setlist.fm…")
            search_button.set_sensitive(False)
            search_url = make_search_url(query)

            def search_worker():
                results = []
                message = (
                    "Aucun résultat exploitable. Cliquez sur « Setlist.fm ↗ » "
                    "pour ouvrir la recherche et coller la liste manuellement."
                )
                try:
                    page_html = self._fetch_setlist_fm_page(search_url)
                    results = self._parse_setlist_fm_search_results(page_html)
                except urllib.error.HTTPError as error:
                    if error.code in (403, 429):
                        message = (
                            f"Setlist.fm refuse la recherche (HTTP {error.code}). "
                            "Cliquez sur « Setlist.fm ↗ » pour continuer dans "
                            "votre navigateur."
                        )
                    else:
                        message = (
                            f"Recherche Setlist.fm impossible (HTTP {error.code}). "
                            "Cliquez sur « Setlist.fm ↗ » pour continuer dans "
                            "votre navigateur."
                        )
                except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
                    message = (
                        f"Recherche Setlist.fm impossible : {error}. Cliquez sur "
                        "« Setlist.fm ↗ » pour continuer dans votre navigateur."
                    )
                GLib.idle_add(
                    show_search_results, generation, results, message
                )

            threading.Thread(target=search_worker, daemon=True).start()

        def on_result_selected(combo):
            setlist_url = combo.get_active_id()
            if not setlist_url:
                return
            async_state["load_generation"] += 1
            generation = async_state["load_generation"]
            status_label.set_text("Chargement de la setlist…")

            def apply_setlist(titles, error_message):
                if (
                    async_state["closed"]
                    or generation != async_state["load_generation"]
                    or combo.get_active_id() != setlist_url
                ):
                    return False
                if titles:
                    buffer = textview.get_buffer()
                    buffer.set_text("\n".join(titles))
                    start = buffer.get_start_iter()
                    buffer.place_cursor(start)
                    textview.scroll_to_iter(
                        start,
                        0.0,
                        False,
                        0.0,
                        0.0,
                    )
                    status_label.set_text(
                        f"{len(titles)} titre(s) chargé(s) dans la liste."
                    )
                else:
                    status_label.set_text(error_message)
                return False

            def load_worker():
                titles = []
                error_message = (
                    "Aucun titre exploitable. Cliquez sur « Setlist.fm ↗ » "
                    "pour ouvrir la setlist et coller les titres manuellement."
                )
                try:
                    page_html = self._fetch_setlist_fm_page(setlist_url)
                    titles = self._parse_setlist_fm_songs(page_html)
                except urllib.error.HTTPError as error:
                    if error.code in (403, 429):
                        error_message = (
                            f"Setlist.fm refuse le chargement (HTTP {error.code}). "
                            "Ouvrez la setlist avec « Setlist.fm ↗ » et collez "
                            "les titres manuellement."
                        )
                    else:
                        error_message = (
                            f"Chargement Setlist.fm impossible (HTTP {error.code}). "
                            "Ouvrez la setlist dans votre navigateur et collez "
                            "les titres manuellement."
                        )
                except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
                    error_message = (
                        f"Chargement Setlist.fm impossible : {error}. Ouvrez la "
                        "setlist dans votre navigateur et collez les titres."
                    )
                GLib.idle_add(apply_setlist, titles, error_message)

            threading.Thread(target=load_worker, daemon=True).start()

        search_button.connect("clicked", search_setlists)
        search_entry.connect("activate", search_setlists)
        browser_button.connect(
            "clicked",
            lambda _button: webbrowser.open(
                make_search_url(search_entry.get_text().strip())
            ),
        )
        results_combo.connect("changed", on_result_selected)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_shadow_type(Gtk.ShadowType.IN)
        scrolled.set_policy(
            Gtk.PolicyType.AUTOMATIC,
            Gtk.PolicyType.AUTOMATIC,
        )
        scrolled.set_min_content_height(180)
        scrolled.set_propagate_natural_height(False)
        box.pack_start(scrolled, True, True, 0)
        textview = Gtk.TextView()
        textbuffer = textview.get_buffer()
        paste_state = {"pending": False}

        def on_textview_paste(_view):
            paste_state["pending"] = True

        def on_textbuffer_paste_done(_buffer, *_args):
            if not paste_state["pending"]:
                return
            paste_state["pending"] = False
            GLib.idle_add(self._clean_pasted_tracklist_buffer, textview)

        textview.connect("paste-clipboard", on_textview_paste)
        textbuffer.connect("paste-done", on_textbuffer_paste_done)
        scrolled.add(textview)
        dialog.show_all()
        response = dialog.run()
        while response == Gtk.ResponseType.OK:
            raw = textbuffer.get_text(
                textbuffer.get_start_iter(), textbuffer.get_end_iter(), True
            )
            raw = self._clean_setlist_ui_text(raw)
            if self._apply_pasted_tracklist(raw):
                break
            dialog.set_modal(False)
            dialog.show_all()
            response = dialog.run()

        async_state["closed"] = True
        async_state["search_generation"] += 1
        async_state["load_generation"] += 1
        dialog.destroy()

    def _apply_pasted_tracklist(self, raw):
        track_number_pattern = re.compile(r"^\s*\d{1,3}\s*[.):\-–—]\s+")
        leading_timestamp_pattern = re.compile(
            r"^\s*[\(\[]?(\d{1,2}:\d{2}(?::\d{2})?)[\)\]]?"
            r"(?:\s*[-–—:|]\s*|\s+)(.+)$"
        )
        trailing_timestamp_pattern = re.compile(
            r"^(.+?)(?:\s*[-–—:|(\[]+\s*|\s+)"
            r"(\d{1,2}:\d{2}(?::\d{2})?)[\)\]]?\s*$"
        )
        entries = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            line = track_number_pattern.sub("", line, count=1)

            timestamp = None
            title_source = line
            match = leading_timestamp_pattern.match(line)
            if match:
                timestamp = self._parse_tracklist_timestamp(match.group(1))
                if timestamp is not None:
                    title_source = match.group(2)
            if timestamp is None:
                match = trailing_timestamp_pattern.match(line)
                if match:
                    timestamp = self._parse_tracklist_timestamp(match.group(2))
                    if timestamp is not None:
                        title_source = match.group(1)

            title = self._clean_tracklist_title(title_source)
            if title:
                entries.append((timestamp, title))

        timed_entries = [
            (stamp, title) for stamp, title in entries if stamp is not None
        ]
        timestamps_increase = all(
            current[0] > previous[0]
            for previous, current in zip(timed_entries, timed_entries[1:])
        )
        rebuild_from_timestamps = len(timed_entries) >= 2 and timestamps_increase
        updated_segments = list(self.detected_segments)
        if rebuild_from_timestamps:
            if self.total_duration <= 0 or not self.current_target_file:
                self._dlg(
                    Gtk.MessageType.WARNING,
                    "Analyse requise",
                    "Analysez d'abord la vidéo ou le fichier audio avant d'appliquer une tracklist minutée.",
                )
                return False

            timed_entries = [
                (stamp, title)
                for stamp, title in timed_entries
                if 0 <= stamp < self.total_duration - 0.5
            ]
            updated_segments = []
            if timed_entries and timed_entries[0][0] > 5.0:
                updated_segments.append(
                    (0.0, timed_entries[0][0], "Intro", True)
                )
            for idx, (stamp, title) in enumerate(timed_entries):
                end = (
                    timed_entries[idx + 1][0]
                    if idx + 1 < len(timed_entries)
                    else self.total_duration
                )
                end = min(end, self.total_duration)
                if end > stamp:
                    updated_segments.append((stamp, end, title, True))
            if not updated_segments:
                self.set_progress(
                    1.0,
                    "Aucun minutage de la tracklist ne correspond à la durée du fichier.",
                    False,
                )
                return True
        else:
            titles = [title for _, title in entries]
            for idx in range(min(len(titles), len(updated_segments))):
                start, end, _, enabled = updated_segments[idx]
                updated_segments[idx] = (
                    start,
                    end,
                    f"{idx+1:02d} - {titles[idx]}",
                    enabled,
                )

        if rebuild_from_timestamps or updated_segments != self.detected_segments:
            self.save_undo_state()
            self.detected_segments = updated_segments
            self.selected_track_idx = -1
            if rebuild_from_timestamps:
                self.wave_zoom = 1.0
                self.wave_offset = 0.0
                self._update_wave_zoom_label()
            self._populate_tree(self.detected_segments, self.total_duration)
            self.set_buttons_sensitive(True)
        return True

    def set_default_cover_icon(self):
        if hasattr(self, "cover_area"):
            self._set_cover_canvas_pixbuf(self.cover_area, None)

    def _compute_smart_square_crop(self, pixbuf):
        width = pixbuf.get_width()
        height = pixbuf.get_height()
        side = min(width, height)
        if side <= 0:
            return 0, 0, 0, 0
        if width == height:
            return 0, 0, side, side

        if width > height:
            max_x = width - side
            preferred_x = max_x // 2
            preferred_y = None
            candidates = [
                (x, 0)
                for x in sorted({0, preferred_x, max_x})
            ]
        else:
            max_y = height - side
            preferred_x = None
            preferred_y = max_y // 3
            candidates = [
                (0, y)
                for y in sorted(
                    {0, preferred_y, max_y // 2, max_y}
                )
            ]

        pixels = pixbuf.get_pixels()
        channels = pixbuf.get_n_channels()
        rowstride = pixbuf.get_rowstride()
        grid_size = min(24, side)

        def detail_score(crop_x, crop_y):
            samples = []
            for grid_y in range(grid_size):
                sample_y = crop_y + min(
                    side - 1,
                    int((grid_y + 0.5) * side / grid_size),
                )
                row = []
                for grid_x in range(grid_size):
                    sample_x = crop_x + min(
                        side - 1,
                        int((grid_x + 0.5) * side / grid_size),
                    )
                    offset = sample_y * rowstride + sample_x * channels
                    luminance = (
                        0.2126 * pixels[offset]
                        + 0.7152 * pixels[offset + 1]
                        + 0.0722 * pixels[offset + 2]
                    )
                    row.append(luminance)
                samples.append(row)

            values = [value for row in samples for value in row]
            mean = sum(values) / len(values)
            variance = sum((value - mean) ** 2 for value in values) / len(values)
            contrast = math.sqrt(variance)
            detail_total = 0.0
            detail_count = 0
            for grid_y, row in enumerate(samples):
                for grid_x, value in enumerate(row):
                    if grid_x:
                        detail_total += abs(value - row[grid_x - 1])
                        detail_count += 1
                    if grid_y:
                        detail_total += abs(
                            value - samples[grid_y - 1][grid_x]
                        )
                        detail_count += 1
            average_detail = detail_total / max(1, detail_count)
            return average_detail + 0.1 * contrast

        best_crop = candidates[0]
        best_score = float("-inf")
        for crop_x, crop_y in candidates:
            score = detail_score(crop_x, crop_y)
            if (
                (crop_x == preferred_x and preferred_x is not None)
                or (crop_y == preferred_y and preferred_y is not None)
            ):
                score += 0.75
            if score > best_score:
                best_crop = (crop_x, crop_y)
                best_score = score

        return best_crop[0], best_crop[1], side, side

    def _configure_cover_canvas(self, area, size):
        area.set_size_request(size, size)
        area.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.SCROLL_MASK
            | Gdk.EventMask.SMOOTH_SCROLL_MASK
        )
        area.connect("draw", self._draw_cover_canvas)
        area.connect("button-press-event", self._on_cover_canvas_button_press)
        area.connect("button-release-event", self._on_cover_canvas_button_release)
        area.connect("motion-notify-event", self._on_cover_canvas_motion)
        area.connect("scroll-event", self._on_cover_canvas_scroll)
        self._cover_canvas_pixbufs[area] = None

    def _compute_cover_crop_rect(self, pixbuf, crop_state=None):
        width = pixbuf.get_width()
        height = pixbuf.get_height()
        base_side = min(width, height)
        if crop_state is None:
            offset_x = self.cover_crop_offset
            offset_y = self.cover_crop_offset_y
            zoom = self.cover_zoom
        else:
            offset_x, offset_y, zoom = crop_state
        zoom = min(2.0, max(1.0, float(zoom)))
        crop_side = max(1, min(base_side, int(round(base_side / zoom))))
        max_x = width - crop_side
        max_y = height - crop_side
        offset_x = min(1.0, max(-1.0, float(offset_x)))
        offset_y = min(1.0, max(-1.0, float(offset_y)))
        crop_x = int(round(max_x * (offset_x + 1.0) / 2.0))
        crop_y = int(round(max_y * (offset_y + 1.0) / 2.0))
        crop_x = min(max_x, max(0, crop_x))
        crop_y = min(max_y, max(0, crop_y))
        return crop_x, crop_y, crop_side, crop_side

    def _get_cover_canvas_crop_state(self, area):
        return self._cover_canvas_crop_states.get(
            area,
            (
                self.cover_crop_offset,
                self.cover_crop_offset_y,
                self.cover_zoom,
            ),
        )

    def _set_cover_canvas_crop_state(self, area, crop_state):
        draft_crop = self._cover_canvas_crop_states.get(area)
        if draft_crop is not None:
            draft_crop[:] = crop_state
        else:
            (
                self.cover_crop_offset,
                self.cover_crop_offset_y,
                self.cover_zoom,
            ) = crop_state

    def _queue_cover_canvas_draws(self):
        for area in tuple(self._cover_canvas_pixbufs):
            area.queue_draw()

    def _set_cover_canvas_pixbuf(self, area, pixbuf, reset_crop=False):
        self._cover_canvas_pixbufs[area] = pixbuf
        if reset_crop:
            if pixbuf is None:
                self._set_cover_canvas_crop_state(area, (0.0, 0.0, 1.0))
            else:
                crop_x, crop_y, side, _ = (
                    self._compute_smart_square_crop(pixbuf)
                )
                max_x = pixbuf.get_width() - side
                max_y = pixbuf.get_height() - side
                self._set_cover_canvas_crop_state(
                    area,
                    (
                        2.0 * crop_x / max_x - 1.0 if max_x else 0.0,
                        2.0 * crop_y / max_y - 1.0 if max_y else 0.0,
                        1.0,
                    ),
                )
        self._queue_cover_canvas_draws()

    def _draw_cover_canvas(self, area, context):
        allocation = area.get_allocation()
        width = max(1, allocation.width)
        height = max(1, allocation.height)
        canvas_side = min(width, height)
        left = (width - canvas_side) / 2.0
        top = (height - canvas_side) / 2.0
        context.set_source_rgb(0.10, 0.12, 0.16)
        context.rectangle(left, top, canvas_side, canvas_side)
        context.fill()

        pixbuf = self._cover_canvas_pixbufs.get(area)
        if pixbuf is None:
            context.set_source_rgba(0.68, 0.74, 0.82, 0.8)
            context.set_line_width(max(1.0, canvas_side / 32.0))
            context.arc(
                left + canvas_side / 2.0,
                top + canvas_side / 2.0,
                canvas_side * 0.28,
                0,
                2 * math.pi,
            )
            context.stroke()
            context.arc(
                left + canvas_side / 2.0,
                top + canvas_side / 2.0,
                canvas_side * 0.07,
                0,
                2 * math.pi,
            )
            context.stroke()
            return False

        crop_x, crop_y, crop_side, _ = self._compute_cover_crop_rect(
            pixbuf,
            self._get_cover_canvas_crop_state(area),
        )
        cropped = pixbuf.new_subpixbuf(crop_x, crop_y, crop_side, crop_side)
        scaled = cropped.scale_simple(
            canvas_side,
            canvas_side,
            GdkPixbuf.InterpType.BILINEAR,
        )
        if scaled is not None:
            Gdk.cairo_set_source_pixbuf(context, scaled, left, top)
            context.paint()
        return False

    def _cover_canvas_size(self, area):
        allocation = area.get_allocation()
        size = min(allocation.width, allocation.height)
        if size > 1:
            return size
        requested_width, requested_height = area.get_size_request()
        return max(1, min(requested_width, requested_height))

    def _on_cover_canvas_button_press(self, area, event):
        if event.button != 1 or self._cover_canvas_pixbufs.get(area) is None:
            return False
        if event.type == Gdk.EventType._2BUTTON_PRESS:
            zoom = self._get_cover_canvas_crop_state(area)[2]
            self._set_cover_canvas_crop_state(area, (0.0, 0.0, zoom))
            self._queue_cover_canvas_draws()
            if area is self.cover_area:
                self._schedule_autosave()
            return True
        crop_state = self._get_cover_canvas_crop_state(area)
        self._cover_canvas_drag[area] = (
            event.x,
            event.y,
            crop_state[0],
            crop_state[1],
        )
        return True

    def _on_cover_canvas_button_release(self, area, _event):
        if area not in self._cover_canvas_drag:
            return False
        del self._cover_canvas_drag[area]
        if area is self.cover_area:
            self._schedule_autosave()
        return True

    def _on_cover_canvas_motion(self, area, event):
        drag = self._cover_canvas_drag.get(area)
        pixbuf = self._cover_canvas_pixbufs.get(area)
        if drag is None or pixbuf is None:
            return False
        start_x, start_y, offset_x, offset_y = drag
        crop_state = self._get_cover_canvas_crop_state(area)
        _, _, crop_side, _ = self._compute_cover_crop_rect(
            pixbuf,
            crop_state,
        )
        canvas_size = self._cover_canvas_size(area)
        max_x = pixbuf.get_width() - crop_side
        max_y = pixbuf.get_height() - crop_side
        new_offset_x, new_offset_y, zoom = crop_state
        if max_x > 0:
            new_offset_x = min(
                1.0,
                max(
                    -1.0,
                    offset_x
                    - 2.0
                    * (event.x - start_x)
                    * crop_side
                    / (canvas_size * max_x),
                ),
            )
        if max_y > 0:
            new_offset_y = min(
                1.0,
                max(
                    -1.0,
                    offset_y
                    - 2.0
                    * (event.y - start_y)
                    * crop_side
                    / (canvas_size * max_y),
                ),
            )
        self._set_cover_canvas_crop_state(
            area,
            (new_offset_x, new_offset_y, zoom),
        )
        self._queue_cover_canvas_draws()
        return True

    def _on_cover_canvas_scroll(self, area, event):
        if self._cover_canvas_pixbufs.get(area) is None:
            return False
        if event.direction == Gdk.ScrollDirection.UP:
            zoom_delta = 0.1
        elif event.direction == Gdk.ScrollDirection.DOWN:
            zoom_delta = -0.1
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            has_deltas, _delta_x, delta_y = event.get_scroll_deltas()
            if not has_deltas or delta_y == 0:
                return False
            zoom_delta = -0.1 * delta_y
        else:
            return False
        offset_x, offset_y, zoom = self._get_cover_canvas_crop_state(area)
        new_zoom = min(2.0, max(1.0, zoom + zoom_delta))
        if new_zoom == zoom:
            return True
        self._set_cover_canvas_crop_state(
            area,
            (offset_x, offset_y, round(new_zoom, 2)),
        )
        self._queue_cover_canvas_draws()
        if area is self.cover_area:
            self._schedule_autosave()
        return True

    def update_cover_preview(self, image_path, preserve_crop=False):
        GLib.idle_add(
            self._apply_cover_preview,
            image_path,
            not preserve_crop,
        )

    def _apply_cover_preview(self, image_path, reset_crop=True):
        if image_path:
            try:
                if not os.path.isfile(image_path):
                    raise OSError(f"Fichier introuvable : {image_path}")
                pb = GdkPixbuf.Pixbuf.new_from_file(image_path)
                self._set_cover_canvas_pixbuf(
                    self.cover_area,
                    pb,
                    reset_crop=reset_crop,
                )
                self.current_cover_path = image_path
                self.btn_clear_cover.set_sensitive(True)
                self._schedule_autosave()
                return
            except (GLib.Error, OSError, ValueError, TypeError):
                logging.warning(
                    "Pochette invalide ou illisible : %s",
                    image_path,
                    exc_info=True,
                )
                self.set_progress(status="Pochette invalide ou illisible")
        self._set_cover_canvas_pixbuf(
            self.cover_area,
            None,
            reset_crop=reset_crop,
        )
        self.current_cover_path = None
        self.set_default_cover_icon()
        self.btn_clear_cover.set_sensitive(False)
        self._schedule_autosave()

    def on_choose_cover_clicked(self, widget):
        dialog = Gtk.FileChooserDialog(title="Choisir une pochette", parent=self, action=Gtk.FileChooserAction.OPEN)
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        if dialog.run() == Gtk.ResponseType.OK:
            self.update_cover_preview(dialog.get_filename())
        dialog.destroy()

    def on_paste_cover_clicked(self, widget):
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        pixbuf = clipboard.wait_for_image()
        if pixbuf is not None:
            dest_cover = os.path.join(self.temp_dir, "clipboard_cover.png")
            pixbuf.savev(dest_cover, "png", [], [])
            self.update_cover_preview(dest_cover)
        else:
            self.show_error("Aucune image trouvée dans le presse-papiers.\nFaites 'Clic droit > Copier l'image' dans votre navigateur puis réessayez.")

    def on_clear_cover_clicked(self, widget):
        self.update_cover_preview(None)

    def on_previous_track_clicked(self, _button):
        self._navigate_selected_track(-1)

    def on_next_track_clicked(self, _button):
        self._navigate_selected_track(1)

    def _navigate_selected_track(self, offset):
        _, paths = self.treeview.get_selection().get_selected_rows()
        if len(paths) != 1:
            return

        current_index = int(paths[0].to_string())
        target_index = current_index + offset
        if not 0 <= target_index < len(self.detected_segments):
            return

        was_playing = self._preview_is_running()
        if was_playing:
            self.stop_audio_preview(reset_controls=False)

        target_path = Gtk.TreePath.new_from_string(str(target_index))
        selection = self.treeview.get_selection()
        selection.unselect_all()
        selection.select_path(target_path)
        self.treeview.set_cursor(
            target_path, self.treeview.get_column(2), False
        )
        self.selected_track_idx = target_index
        self.last_wave_click_time = self.detected_segments[target_index][0]
        self.refresh_waveform_image()

        if was_playing:
            self.on_preview_audio_clicked(self.btn_play, mode="cursor")

    def _update_track_navigation_buttons(self, enabled=True):
        index = self.selected_track_idx
        has_selection = 0 <= index < len(self.detected_segments)
        self.btn_previous_track.set_sensitive(
            enabled and has_selection and index > 0
        )
        self.btn_next_track.set_sensitive(
            enabled
            and has_selection
            and index < len(self.detected_segments) - 1
        )

    def on_selection_changed(self, selection):
        _, paths = selection.get_selected_rows()
        c = len(paths)
        self.btn_rename.set_sensitive(c == 1)
        self.btn_split.set_sensitive(c == 1)
        self.btn_preview_audio.set_sensitive(c == 1)
        self.btn_preview_end.set_sensitive(c == 1)
        self.btn_start_minus.set_sensitive(c == 1)
        self.btn_start_plus.set_sensitive(c == 1)
        self.btn_end_minus.set_sensitive(c == 1)
        self.btn_end_plus.set_sensitive(c == 1)
        self.btn_delete.set_sensitive(c >= 1)
        contig = c >= 2 and all(int(paths[i].to_string()) + 1 == int(paths[i+1].to_string()) for i in range(c - 1))
        self.btn_merge.set_sensitive(contig)
        self.selected_track_idx = int(paths[0].to_string()) if c == 1 else -1
        self._update_track_navigation_buttons()
        if hasattr(self, "btn_wave_zoom"):
            self.btn_wave_zoom.set_sensitive(c == 1 and bool(self.waveform_peaks))
            if c != 1 and self.btn_wave_zoom.get_active():
                self.btn_wave_zoom.set_active(False)
            elif c == 1 and self.btn_wave_zoom.get_active():
                self._zoom_to_selected_track()
        if hasattr(self, "wave_area"):
            self.refresh_waveform_image()

    def save_undo_state(self):
        self.undo_stack.append(
            (list(self.detected_segments), list(self.markers), self._last_added_marker)
        )
        if len(self.undo_stack) > 30:
            self.undo_stack.pop(0)
        if hasattr(self, "btn_undo"):
            self.btn_undo.set_sensitive(True)

    def on_segment_enabled_toggled(self, _renderer, path):
        idx = int(path)
        if not 0 <= idx < len(self.detected_segments):
            return
        self.save_undo_state()
        start, end, title, enabled = self.detected_segments[idx]
        self.detected_segments[idx] = (start, end, title, not enabled)
        self.liststore[idx][0] = not enabled

    def on_clean_short_segments(self, widget):
        if not self.detected_segments:
            return
        short_indices = [
            idx for idx, (start, end, _, _) in enumerate(self.detected_segments)
            if end - start < 30.0
        ]
        if not short_indices:
            self.set_progress(1.0, "Aucune piste de moins de 30 secondes à nettoyer.", False)
            return

        if len(short_indices) == len(self.detected_segments):
            short_indices.remove(0)
            if not short_indices:
                self.set_progress(1.0, "Une seule piste conservée ; aucune piste supprimée.", False)
                return

        removed_count = len(short_indices)
        self.save_undo_state()
        removed_indices = set(short_indices)
        self.detected_segments = [
            segment for idx, segment in enumerate(self.detected_segments)
            if idx not in removed_indices
        ]
        self.detected_segments = self._renumber_segments(self.detected_segments)
        self._populate_tree(self.detected_segments, self.total_duration)
        self.set_buttons_sensitive(True)
        self.set_progress(
            1.0,
            f"Nettoyage terminé : {removed_count} piste(s) de moins de 30 secondes supprimée(s).",
            False,
        )

    def on_undo_clicked(self, widget):
        if not self.undo_stack:
            return
        previous_segments, previous_markers, previous_last_added = self.undo_stack.pop()
        self.detected_segments = previous_segments
        self.markers = previous_markers
        self._last_added_marker = previous_last_added
        self.selected_track_idx = -1
        self._populate_tree(self.detected_segments, self.total_duration)
        self.set_buttons_sensitive(True)

    def on_window_key_press(self, widget, event):
        question_shortcut = event.keyval == Gdk.KEY_question or (
            event.keyval == Gdk.KEY_slash
            and bool(event.state & Gdk.ModifierType.SHIFT_MASK)
        )
        if (
            question_shortcut
            and event.state & Gdk.ModifierType.CONTROL_MASK
        ):
            self.on_show_shortcuts_clicked(None)
            return True

        if self._text_editor_has_focus():
            return False

        if event.keyval == Gdk.KEY_F2:
            _, paths = self.treeview.get_selection().get_selected_rows()
            if len(paths) == 1:
                self._select_and_edit_title_path(paths[0])
                return True

        if (
            event.keyval in (Gdk.KEY_i, Gdk.KEY_I, Gdk.KEY_o, Gdk.KEY_O)
            and not (
                event.state
                & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK)
            )
            and 0 <= self.selected_track_idx < len(self.detected_segments)
        ):
            idx = self.selected_track_idx
            start, end, title, enabled = self.detected_segments[idx]
            position = self._current_marker_position()
            if position is not None:
                if event.keyval in (Gdk.KEY_i, Gdk.KEY_I):
                    previous_end = (
                        self.detected_segments[idx - 1][1] if idx > 0 else 0.0
                    )
                    if previous_end <= position <= end - 1.0:
                        self.save_undo_state()
                        self.detected_segments[idx] = (
                            position, end, title, enabled
                        )
                        self.liststore[idx][3] = self.format_time(position)
                        self.liststore[idx][5] = self.format_time(end - position)
                        self.refresh_waveform_image()
                        return True
                else:
                    next_start = (
                        self.detected_segments[idx + 1][0]
                        if idx + 1 < len(self.detected_segments)
                        else self.total_duration
                    )
                    if start + 1.0 <= position <= next_start:
                        self.save_undo_state()
                        self.detected_segments[idx] = (
                            start, position, title, enabled
                        )
                        self.liststore[idx][4] = self.format_time(position)
                        self.liststore[idx][5] = self.format_time(position - start)
                        self.refresh_waveform_image()
                        return True

        if (event.state & Gdk.ModifierType.CONTROL_MASK) and event.keyval in (Gdk.KEY_z, Gdk.KEY_Z):
            if self.undo_stack and self.btn_undo.get_sensitive():
                self.on_undo_clicked(None)
                return True
        if (event.state & Gdk.ModifierType.CONTROL_MASK) and event.keyval in (Gdk.KEY_s, Gdk.KEY_S):
            self.on_save_project_clicked(None)
            return True

        if event.keyval in (Gdk.KEY_m, Gdk.KEY_M):
            if event.state & Gdk.ModifierType.CONTROL_MASK:
                self._split_at_markers()
                return True
            if event.state & Gdk.ModifierType.SHIFT_MASK:
                self._remove_marker()
                return True
            self._add_marker()
            return True

        if event.keyval in (Gdk.KEY_t, Gdk.KEY_T):
            _, paths = self.treeview.get_selection().get_selected_rows()
            if len(paths) == 1:
                self.on_transition_preview_clicked()
                return True

        if event.keyval == Gdk.KEY_space:
            if self._preview_is_running():
                self.stop_audio_preview()
                return True
            if not self.current_target_file:
                return False
            self.on_preview_audio_clicked(None, mode="cursor")
            return True

        if event.keyval in (Gdk.KEY_Left, Gdk.KEY_Right) and self.total_duration > 0:
            delta = 0.1 if event.state & Gdk.ModifierType.SHIFT_MASK else 1.0
            if event.keyval == Gdk.KEY_Left:
                delta = -delta
            self._move_wave_cursor(delta)
            return True

        if event.keyval in (Gdk.KEY_s, Gdk.KEY_S) and self.last_wave_click_time is not None:
            for idx, (start, end, _, _) in enumerate(self.detected_segments):
                if start <= self.last_wave_click_time <= end:
                    return self._split_segment_at_time(idx, self.last_wave_click_time)

        if event.keyval == Gdk.KEY_Delete:
            _, paths = self.treeview.get_selection().get_selected_rows()
            if paths:
                self.on_delete_clicked(None)
                return True
        return False

    def _run_header_menu_action(self, _button, callback):
        self.app_menu_popover.popdown()
        GLib.idle_add(callback, None)

    def on_show_shortcuts_clicked(self, _button):
        dialog = Gtk.Dialog(
            title="Raccourcis clavier",
            transient_for=self,
            flags=0,
        )
        dialog.add_button("Fermer", Gtk.ResponseType.CLOSE)
        dialog.set_default_response(Gtk.ResponseType.CLOSE)
        dialog.set_default_size(580, 500)

        grid = Gtk.Grid(
            row_spacing=5,
            column_spacing=14,
            margin=12,
        )
        sections = (
            (
                "Lecture et navigation",
                (
                    ("Espace", "Lire ou arrêter la lecture depuis le curseur."),
                    ("← / →", "Déplacer le curseur d’une seconde."),
                    ("Maj + ← / →", "Déplacer le curseur de 0,1 seconde."),
                    ("S", "Scinder la piste au curseur de l’onde."),
                    ("T", "Préécouter la transition de la piste sélectionnée."),
                ),
            ),
            (
                "Onde sonore et zoom",
                (
                    ("Ctrl + molette", "Zoomer sur l’onde sonore."),
                    ("Maj + molette", "Défiler horizontalement dans l’onde."),
                    ("Alt (maintenu)", "Désactiver le magnétisme aux creux de silence."),
                ),
            ),
            (
                "Marqueurs",
                (
                    ("M", "Ajouter un marqueur à la position courante."),
                    ("Maj + M", "Supprimer le dernier marqueur ajouté."),
                    ("Ctrl + M", "Scinder les pistes aux marqueurs."),
                ),
            ),
            (
                "Calage des pistes",
                (
                    ("I / O", "Caler le début ou la fin de la piste sélectionnée."),
                ),
            ),
            (
                "Édition du tableau",
                (
                    ("F2", "Renommer la piste sélectionnée."),
                    ("Tab / Maj + Tab", "Valider et passer au titre suivant ou précédent."),
                    ("Suppr", "Supprimer les pistes sélectionnées."),
                    ("Ctrl + Z", "Annuler la dernière modification."),
                    ("Ctrl + S", "Enregistrer le projet."),
                ),
            ),
            (
                "Application",
                (
                    ("Ctrl + ?", "Afficher cette fenêtre de raccourcis."),
                ),
            ),
            (
                "Galerie de pochettes",
                (
                    ("Ctrl + V", "Coller les images copiées dans la galerie de pochettes."),
                ),
            ),
        )
        row = 0
        for section, shortcuts in sections:
            heading = Gtk.Label(label=section, xalign=0)
            heading.get_style_context().add_class("section-title")
            grid.attach(heading, 0, row, 2, 1)
            row += 1
            for keys, description in shortcuts:
                key_label = Gtk.Label(label=keys, xalign=1)
                key_label.set_valign(Gtk.Align.START)
                description_label = Gtk.Label(
                    label=description,
                    xalign=0,
                    yalign=0,
                )
                description_label.set_line_wrap(True)
                description_label.set_max_width_chars(52)
                description_label.set_halign(Gtk.Align.START)
                grid.attach(key_label, 0, row, 1, 1)
                grid.attach(description_label, 1, row, 1, 1)
                row += 1
            row += 1

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(
            Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC
        )
        scrolled.set_size_request(520, 410)
        scrolled.add(grid)
        dialog.get_content_area().pack_start(scrolled, True, True, 0)
        dialog.show_all()
        dialog.run()
        dialog.destroy()

    def on_open_repository_clicked(self, _button):
        repository_url = "https://github.com/Phigen/ConcertSplitter"
        try:
            opened = Gtk.show_uri_on_window(
                self, repository_url, Gdk.CURRENT_TIME
            )
        except GLib.Error as error:
            self.show_error(f"Impossible d’ouvrir le dépôt GitHub :\n{error}")
            return
        if not opened:
            self.show_error("Impossible d’ouvrir le dépôt GitHub dans le navigateur.")

    def on_about_clicked(self, _button):
        dialog = Gtk.Dialog(
            title="À propos de ConcertSplitter",
            transient_for=self,
            modal=True,
        )
        dialog.add_button("Fermer", Gtk.ResponseType.CLOSE)
        dialog.set_default_response(Gtk.ResponseType.CLOSE)
        dialog.set_default_size(400, 380)
        dialog.set_size_request(400, -1)
        dialog.set_resizable(False)
        dialog.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)

        content = dialog.get_content_area()
        content.set_spacing(10)
        content.set_margin_top(18)
        content.set_margin_bottom(14)
        content.set_margin_start(18)
        content.set_margin_end(18)
        base_dir = os.path.dirname(os.path.abspath(__file__))
        icon_candidates = (
            os.path.join(base_dir, "concertsplitter.png"),
            os.path.join(os.environ.get("APPDIR", ""), "concertsplitter.png"),
            "concertsplitter.png",
        )
        logo = None
        for icon_path in icon_candidates:
            if not os.path.isfile(icon_path):
                continue
            try:
                logo = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                    icon_path, 96, 96, True
                )
            except (GLib.Error, OSError) as error:
                logging.debug("Impossible de charger le logo %s : %s", icon_path, error)
                continue
            break

        logo_image = (
            Gtk.Image.new_from_pixbuf(logo)
            if logo is not None
            else Gtk.Image.new_from_icon_name(
                "audio-x-generic", Gtk.IconSize.DIALOG
            )
        )
        logo_image.set_size_request(96, 96)
        logo_image.set_halign(Gtk.Align.CENTER)
        if logo is None:
            logo_image.set_pixel_size(96)
        content.pack_start(logo_image, False, False, 0)

        title = Gtk.Label()
        title.set_markup("<span size='large' weight='bold'>ConcertSplitter v3.4.0</span>")
        title.set_xalign(0.5)
        title.set_justify(Gtk.Justification.CENTER)
        content.pack_start(title, False, False, 0)

        description = Gtk.Label(
            label="Découpez, organisez et exportez les pistes de vos concerts."
        )
        description.set_line_wrap(True)
        description.set_justify(Gtk.Justification.CENTER)
        description.set_xalign(0.5)
        content.pack_start(description, False, False, 0)

        repository_link = Gtk.LinkButton.new_with_label(
            "https://github.com/Phigen/ConcertSplitter", "Dépôt GitHub • Phigen/ConcertSplitter"
        )
        repository_link.set_halign(Gtk.Align.CENTER)
        content.pack_start(repository_link, False, False, 0)

        credits = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=3
        )
        creator_credit = Gtk.Label()
        creator_credit.set_markup("<b>Créé par Phigen</b>")
        creator_credit.set_xalign(0.5)
        credits.pack_start(creator_credit, False, False, 0)
        additional_credits = Gtk.Label()
        additional_credits.set_markup(
            "<span size='small'>(avec l'assistance de Google Gemini et "
            "GitHub Copilot) • Licence MIT</span>"
        )
        additional_credits.set_xalign(0.5)
        additional_credits.set_justify(Gtk.Justification.CENTER)
        additional_credits.set_line_wrap(True)
        credits.pack_end(additional_credits, False, False, 0)
        content.pack_end(credits, False, False, 0)

        dialog.show_all()
        dialog.run()
        dialog.destroy()

    def _text_editor_has_focus(self):
        focused = self.get_focus()
        return isinstance(focused, (Gtk.Entry, Gtk.TextView))

    def _normalize_markers(self, markers, duration=None):
        normalized = []
        for marker in sorted(markers):
            marker = float(marker)
            if duration is not None and marker > duration:
                continue
            if not normalized or marker - normalized[-1] > 0.2:
                normalized.append(marker)
        return normalized

    def _current_marker_position(self):
        if (
            self._preview_is_running()
            and self.active_preview_mode == "cursor"
            and self.playback_position is not None
        ):
            return self.playback_position
        return self.last_wave_click_time

    def on_tree_button_press(self, widget, event):
        if event.button != 3:
            return False
        clicked = widget.get_path_at_pos(int(event.x), int(event.y))
        if clicked is None:
            return False
        path = clicked[0]
        selection = widget.get_selection()
        _, selected_paths = selection.get_selected_rows()
        if not any(
            selected_path.to_string() == path.to_string()
            for selected_path in selected_paths
        ):
            selection.unselect_all()
            selection.select_path(path)
        self.tree_context_menu.popup_at_pointer(event)
        return True

    @staticmethod
    def _median_amplitude(values):
        ordered = sorted(values)
        middle = len(ordered) // 2
        if len(ordered) % 2:
            return ordered[middle]
        return (ordered[middle - 1] + ordered[middle]) / 2.0

    def _detect_waveform_transition(self, start, end, from_start, max_offset):
        if not self.waveform_peaks or self.total_duration <= 0:
            return None

        sample_count = len(self.waveform_peaks)
        seconds_per_sample = self.total_duration / sample_count
        if seconds_per_sample > 1.0:
            return None
        start_idx = max(0, int(start / self.total_duration * sample_count))
        end_idx = min(
            sample_count,
            int(end / self.total_duration * sample_count) + 1,
        )
        amplitudes = []
        for sample_idx in range(start_idx, end_idx):
            point = self.waveform_peaks[sample_idx]
            if isinstance(point, dict):
                amplitude = point.get("amplitude", point.get("amp", 0.0))
            elif isinstance(point, (tuple, list)):
                amplitude = point[0] if point else 0.0
            else:
                amplitude = point
            try:
                amplitude = abs(float(amplitude))
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(amplitude):
                amplitudes.append(amplitude)

        if from_start:
            amplitudes = amplitudes[: int(45.0 / seconds_per_sample) + 1]
        else:
            amplitudes = list(reversed(amplitudes))
            amplitudes = amplitudes[: int(45.0 / seconds_per_sample) + 1]
        if not amplitudes:
            return None

        window_size = max(1, int(round(2.0 / seconds_per_sample)))
        step_size = max(1, int(round(0.5 / seconds_per_sample)))
        last_candidate = min(
            len(amplitudes) - 2 * window_size,
            int(max_offset / seconds_per_sample),
        )
        for candidate in range(window_size, last_candidate + 1, step_size):
            before = self._median_amplitude(
                amplitudes[candidate - window_size:candidate]
            )
            after = self._median_amplitude(
                amplitudes[candidate:candidate + window_size]
            )
            confirmation = self._median_amplitude(
                amplitudes[candidate + window_size:candidate + 2 * window_size]
            )
            contrast = abs(after - before)
            if (
                contrast >= 0.08
                and max(before, after) / max(min(before, after), 0.01) >= 1.8
                and abs(confirmation - before) >= contrast * 0.5
                and abs(confirmation - after) <= contrast * 0.75
            ):
                fine_window = max(
                    1, int(round(0.5 / seconds_per_sample))
                )
                fine_start = max(1, candidate - step_size)
                fine_end = min(
                    len(amplitudes) - fine_window,
                    candidate + 2 * step_size,
                    int(max_offset / seconds_per_sample),
                )
                refined_candidate = candidate
                strongest_fine_contrast = 0.0
                for boundary in range(fine_start, fine_end + 1):
                    fine_before = self._median_amplitude(
                        amplitudes[boundary - fine_window:boundary]
                    )
                    fine_after = self._median_amplitude(
                        amplitudes[boundary:boundary + fine_window]
                    )
                    fine_contrast = abs(fine_after - fine_before)
                    if (
                        fine_contrast >= 0.08
                        and max(fine_before, fine_after)
                        / max(min(fine_before, fine_after), 0.01) >= 1.8
                        and fine_contrast > strongest_fine_contrast
                    ):
                        refined_candidate = boundary
                        strongest_fine_contrast = fine_contrast
                refined_offset = (
                    refined_candidate + fine_window / 2.0
                ) * seconds_per_sample
                return min(max_offset, refined_offset)
        return None

    def on_trim_selected_segments(self, _menu_item):
        _, paths = self.treeview.get_selection().get_selected_rows()
        indices = sorted(
            int(path.to_string())
            for path in paths
            if 0 <= int(path.to_string()) < len(self.detected_segments)
        )
        if not indices:
            return

        minimum_duration = 2.0
        respiration = 0.3
        updates = {}
        trimmed_edges = 0
        for idx in indices:
            start, end, title, enabled = self.detected_segments[idx]
            duration = end - start
            if duration < 10.0 or not self.waveform_peaks:
                continue

            start_offset = self._detect_waveform_transition(
                start,
                end,
                True,
                min(45.0, duration - minimum_duration + respiration),
            )
            new_start = (
                start + max(0.0, start_offset - respiration)
                if start_offset is not None
                else start
            )
            remaining_duration = end - new_start
            end_offset = self._detect_waveform_transition(
                new_start,
                end,
                False,
                min(
                    45.0,
                    remaining_duration - minimum_duration + respiration,
                ),
            )
            new_end = (
                end - max(0.0, end_offset - respiration)
                if end_offset is not None
                else end
            )
            if new_end - new_start < minimum_duration:
                continue
            if new_start != start or new_end != end:
                updates[idx] = (new_start, new_end, title, enabled)
                trimmed_edges += int(new_start != start) + int(new_end != end)

        if updates:
            self.save_undo_state()
            for idx, (start, end, title, enabled) in updates.items():
                self.detected_segments[idx] = (start, end, title, enabled)
                self.liststore[idx][3] = self.format_time(start)
                self.liststore[idx][4] = self.format_time(end)
                self.liststore[idx][5] = self.format_time(end - start)
            self.refresh_waveform_image()
            self._show_temporary_status(
                f"Rognage terminé : {len(updates)} piste(s), "
                f"{trimmed_edges} bord(s) ajusté(s)."
            )
        else:
            self._show_temporary_status(
                "Aucune transition nette détectée ; pistes inchangées."
            )

    def _show_temporary_status(self, message):
        previous_status = self.lbl_status.get_text()
        self._status_message_generation += 1
        generation = self._status_message_generation
        self.lbl_status.set_text(message)
        GLib.timeout_add(
            2200,
            self._clear_temporary_status,
            generation,
            message,
            previous_status,
        )

    def _clear_temporary_status(self, generation, message, previous_status):
        if (
            generation == self._status_message_generation
            and self.lbl_status.get_text() == message
        ):
            self.lbl_status.set_text(previous_status)
        return False

    def _add_marker(self):
        position = self._current_marker_position()
        if position is None or self.total_duration <= 0:
            return
        position = max(0.0, min(self.total_duration, position))
        nearby_marker = next(
            (marker for marker in self.markers if abs(marker - position) <= 0.2),
            None,
        )
        if nearby_marker is None:
            self.markers = self._normalize_markers([*self.markers, position])
            nearby_marker = min(self.markers, key=lambda marker: abs(marker - position))
        self._last_added_marker = nearby_marker
        self.refresh_waveform_image()
        self._schedule_autosave()
        count = len(self.markers)
        position_seconds = int(round(position))
        self._show_temporary_status(
            f"Marqueur ajouté à "
            f"{position_seconds // 60:02d}:{position_seconds % 60:02d} — "
            f"{count} marqueur{'s' if count != 1 else ''}"
        )

    def _remove_marker(self):
        if not self.markers:
            return
        position = self._current_marker_position()
        closest = (
            min(self.markers, key=lambda marker: abs(marker - position))
            if position is not None
            else None
        )
        if closest is not None and abs(closest - position) < 3.0:
            marker_to_remove = closest
        elif self._last_added_marker in self.markers:
            marker_to_remove = self._last_added_marker
        else:
            marker_to_remove = self.markers[-1]
        self.markers.remove(marker_to_remove)
        if self._last_added_marker == marker_to_remove:
            self._last_added_marker = self.markers[-1] if self.markers else None
        self.refresh_waveform_image()
        self._schedule_autosave()

    def _split_at_markers(self):
        if not self.markers or self.total_duration <= 0:
            return

        markers = self._normalize_markers(self.markers, self.total_duration)
        if self.detected_segments:
            split_segments = []
            for start, end, title, enabled in self.detected_segments:
                cuts = [marker for marker in markers if start < marker < end]
                if not cuts:
                    split_segments.append((start, end, title, enabled))
                    continue
                clean_title = re.sub(r"^\d+\s*-\s*", "", title).strip()
                clean_title = re.sub(
                    r"(?:\s*\(Partie\s*\d+\))+", "", clean_title
                ).strip()
                boundaries = [start, *cuts, end]
                for part_index, (part_start, part_end) in enumerate(
                    zip(boundaries, boundaries[1:]), 1
                ):
                    if re.match(r"^Piste\s*\d+$", clean_title, re.IGNORECASE):
                        part_title = f"Piste {len(split_segments) + 1:02d}"
                    else:
                        part_title = (
                            f"{len(split_segments) + 1:02d} - {clean_title} "
                            f"(Partie {part_index})"
                        )
                    split_segments.append(
                        (part_start, part_end, part_title, enabled)
                    )
            updated_segments = self._renumber_segments(split_segments)
        else:
            cuts = [marker for marker in markers if 0.0 < marker < self.total_duration]
            boundaries = [0.0, *cuts, self.total_duration]
            updated_segments = [
                (start, end, f"Piste {index:02d}", True)
                for index, (start, end) in enumerate(
                    zip(boundaries, boundaries[1:]), 1
                )
                if end > start
            ]

        self.save_undo_state()
        self.detected_segments = updated_segments
        self.markers = []
        self._last_added_marker = None
        self.selected_track_idx = -1
        self._populate_tree(self.detected_segments, self.total_duration)
        self.set_buttons_sensitive(True)

    def _move_wave_cursor(self, delta):
        if self.last_wave_click_time is None:
            if 0 <= self.selected_track_idx < len(self.detected_segments):
                self.last_wave_click_time = self.detected_segments[self.selected_track_idx][0]
            else:
                self.last_wave_click_time = 0.0
        self.last_wave_click_time = max(
            0.0, min(self.total_duration, self.last_wave_click_time + delta)
        )
        self.btn_preview_cursor.set_sensitive(True)
        self.refresh_waveform_image()

    def on_title_edited(self, widget, path, new_text):
        if new_text.strip():
            self.save_undo_state()
            idx = int(path)
            s, e, _, enabled = self.detected_segments[idx]
            self.detected_segments[idx] = (s, e, new_text.strip(), enabled)
            self.liststore[idx][2] = new_text.strip()

    def on_title_editing_started(self, renderer, editable, path):
        editable.connect(
            "key-press-event",
            self.on_title_editor_key_press,
            path,
        )

    def on_title_editor_key_press(self, entry, event, path):
        if event.keyval not in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            return False

        current_index = int(path)
        backwards = (
            event.keyval == Gdk.KEY_ISO_Left_Tab
            or bool(event.state & Gdk.ModifierType.SHIFT_MASK)
        )
        next_index = current_index + (-1 if backwards else 1)
        entry.editing_done()
        if 0 <= next_index < len(self.detected_segments):
            GLib.idle_add(self._start_title_edit_for_index, next_index)
        return True

    def _select_and_edit_title_path(self, path):
        selection = self.treeview.get_selection()
        selection.unselect_all()
        selection.select_path(path)
        self.treeview.set_cursor(path, self.treeview.get_column(2), True)

    def _start_title_edit_for_index(self, index):
        if not 0 <= index < len(self.detected_segments):
            return False
        path = Gtk.TreePath.new_from_string(str(index))
        self._select_and_edit_title_path(path)
        return False

    def on_rename_clicked(self, widget):
        _, paths = self.treeview.get_selection().get_selected_rows()
        if len(paths) == 1:
            self.treeview.set_cursor(paths[0], self.treeview.get_column(2), True)

    def on_merge_clicked(self, widget):
        _, paths = self.treeview.get_selection().get_selected_rows()
        indices = sorted([int(p.to_string()) for p in paths])
        if len(indices) < 2:
            return
        self.save_undo_state()
        f, l = indices[0], indices[-1]
        merged = (
            self.detected_segments[f][0],
            self.detected_segments[l][1],
            self.detected_segments[f][2],
            all(segment[3] for segment in self.detected_segments[f:l + 1]),
        )
        self.detected_segments = self._renumber_segments(self.detected_segments[:f] + [merged] + self.detected_segments[l+1:])
        self._populate_tree(self.detected_segments, self.total_duration)
        self.set_buttons_sensitive(True)

    def on_tree_key_press(self, widget, event):
        if (
            event.keyval == Gdk.KEY_F2
            and not self._text_editor_has_focus()
        ):
            _, paths = self.treeview.get_selection().get_selected_rows()
            if len(paths) == 1:
                self._select_and_edit_title_path(paths[0])
                return True
        if event.keyval == Gdk.KEY_Delete and not self._text_editor_has_focus():
            self.on_delete_clicked(None)
            return True
        return False

    def on_delete_clicked(self, widget):
        _, paths = self.treeview.get_selection().get_selected_rows()
        if paths:
            self.save_undo_state()
        for idx in sorted([int(p.to_string()) for p in paths], reverse=True):
            del self.detected_segments[idx]
        self.detected_segments = self._renumber_segments(self.detected_segments)
        self._populate_tree(self.detected_segments, self.total_duration)
        self.set_buttons_sensitive(True)

    def _renumber_segments(self, segs):
        out = []
        for i, (s, e, t, enabled) in enumerate(segs, 1):
            if re.match(r"^Piste \d+$", t):
                t = f"Piste {i:02d}"
            elif re.match(r"^\d+\s*-\s*", t):
                t = re.sub(r"^\d+\s*-\s*", f"{i:02d} - ", t)
            out.append((s, e, t, enabled))
        return out

    def auto_fill_metadata(self, filename, video_info=None):
        self._metadata_autofill_generation += 1
        generation = self._metadata_autofill_generation
        info = video_info if isinstance(video_info, dict) else {}
        raw_title = info.get("title")
        if not isinstance(raw_title, str) or not raw_title.strip():
            raw_title = os.path.splitext(os.path.basename(filename))[0]
        clean = raw_title.strip()
        noise_tokens = (
            r"(?:full\s+concert|arte\s+concert|concert\s+arte|"
            r"hd(?:\s*\d{3,4}p)?|4k(?:\s+uhd)?|uhd|"
            r"official(?:\s+(?:video|audio|music\s+video))?|live)"
        )
        clean = re.sub(
            re.compile(
                rf"\s*(?:\(\s*{noise_tokens}\s*\)|\[\s*{noise_tokens}\s*\])",
                re.IGNORECASE,
            ),
            " ",
            clean,
        )
        clean = re.sub(r"\s+", " ", clean).strip()

        year_pattern = r"(?:199\d|20[0-2]\d)"
        year_match = re.search(
            rf"\(\s*(?P<parenthesized>{year_pattern})\s*\)"
            rf"|\[\s*(?P<bracketed>{year_pattern})\s*\]"
            rf"|(?<!\w)(?P<trailing>{year_pattern})\s*$",
            clean,
        )
        title_year = None
        if year_match:
            title_year = (
                year_match.group("parenthesized")
                or year_match.group("bracketed")
                or year_match.group("trailing")
            )
            clean = f"{clean[:year_match.start()]} {clean[year_match.end():]}"
            clean = re.sub(r"\s+", " ", clean).strip(" \t-–—|:()[]")

        video_year = None
        for year_value in (info.get("release_year"), info.get("upload_date")):
            if year_value is None:
                continue
            year_match = re.match(r"^(\d{4})", str(year_value).strip())
            if year_match and year_match.group(1) != "0000":
                video_year = year_match.group(1)
                break

        artist = None
        album = clean
        title_parts = re.split(r"\s+(?:-|–)\s+", clean, maxsplit=1)
        if len(title_parts) == 2:
            artist, album = title_parts[0].strip(), title_parts[1].strip()
        else:
            for artist_field in ("artist", "creator", "series", "alt_title"):
                video_artist = info.get(artist_field)
                if isinstance(video_artist, str) and video_artist.strip():
                    artist = video_artist.strip()
                    break
            video_album = info.get("album")
            if isinstance(video_album, str) and video_album.strip():
                album = video_album.strip()

        GLib.idle_add(
            self._apply_auto_filled_metadata,
            artist,
            album,
            video_year or title_year,
            generation,
        )

    def _apply_auto_filled_metadata(self, artist, album, year, generation):
        if generation != self._metadata_autofill_generation:
            return False
        if artist and not self.entry_artist.get_text().strip():
            self.entry_artist.set_text(artist)
        if album and not self.entry_album.get_text().strip():
            self.entry_album.set_text(album)
        current_year = self.entry_year.get_text().strip()
        if (
            year
            and not self._year_manually_modified
            and (not current_year or current_year == self.default_year)
        ):
            self._setting_year_programmatically = True
            try:
                self.entry_year.set_text(year)
            finally:
                self._setting_year_programmatically = False
        return False

    def _on_year_entry_changed(self, widget):
        if not self._setting_year_programmatically:
            self._year_manually_modified = True
        self._schedule_autosave(widget)

    def on_browse_input(self, widget):
        d = Gtk.FileChooserDialog(title="Fichier source", parent=self, action=Gtk.FileChooserAction.OPEN)
        d.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        if d.run() == Gtk.ResponseType.OK:
            self.entry_file.set_text(d.get_filename())
        d.destroy()

    def on_save_project_clicked(self, widget):
        source_file = self.current_target_file
        if not source_file or not os.path.isfile(source_file):
            self.show_error("Aucun fichier audio source valide à enregistrer dans le projet.")
            return

        if self.current_project_path:
            self.save_project_to_path(self.current_project_path)
            return

        project_name = self.entry_album.get_text().strip()
        if not project_name:
            project_name = os.path.splitext(os.path.basename(source_file))[0]
        chooser = Gtk.FileChooserDialog(
            title="Enregistrer le projet",
            parent=self,
            action=Gtk.FileChooserAction.SAVE,
        )
        chooser.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_SAVE, Gtk.ResponseType.OK)
        chooser.set_do_overwrite_confirmation(True)
        chooser.set_current_name(f"{self.sanitize_filename(project_name)}.csplit.json")
        project_filter = Gtk.FileFilter()
        project_filter.set_name("Projets ConcertSplitter (*.csplit.json)")
        project_filter.add_pattern("*.csplit.json")
        chooser.add_filter(project_filter)
        if chooser.run() == Gtk.ResponseType.OK:
            self.save_project_to_path(chooser.get_filename())
        chooser.destroy()

    def save_project_to_path(self, filepath):
        source_file = self.current_target_file
        if not source_file or not os.path.isfile(source_file):
            self.show_error("Aucun fichier audio source valide à enregistrer dans le projet.")
            return False

        if not filepath.lower().endswith(".csplit.json"):
            filepath += ".csplit.json"
        project = self._build_project_data()

        temp_path = None
        try:
            self._add_cover_data(project)
            project_dir = os.path.dirname(os.path.abspath(filepath))
            fd, temp_path = tempfile.mkstemp(prefix=".csplit-", suffix=".tmp", dir=project_dir)
            with os.fdopen(fd, "w", encoding="utf-8") as project_file:
                json.dump(project, project_file, ensure_ascii=False, indent=2)
                project_file.write("\n")
            os.replace(temp_path, filepath)
        except (OSError, TypeError, ValueError) as error:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
            self.show_error(f"Impossible d'enregistrer le projet :\n{error}")
            return False

        self.current_project_path = os.path.abspath(filepath)
        self._clear_autosave_file()
        self.set_progress(1.0, f"Projet enregistré : {os.path.basename(filepath)}", False)
        return True

    def on_open_project_clicked(self, widget):
        chooser = Gtk.FileChooserDialog(
            title="Ouvrir un projet",
            parent=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        chooser.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        project_filter = Gtk.FileFilter()
        project_filter.set_name("Projets ConcertSplitter (*.csplit.json)")
        project_filter.add_pattern("*.csplit.json")
        chooser.add_filter(project_filter)
        if chooser.run() == Gtk.ResponseType.OK:
            self.open_project_from_path(chooser.get_filename())
        chooser.destroy()

    def open_project_from_path(self, filepath, allow_source_redownload=False):
        try:
            with open(filepath, "r", encoding="utf-8") as project_file:
                raw_project = json.load(project_file)
            project = self._validate_project(raw_project, filepath)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            self.show_error(f"Impossible d'ouvrir le projet :\n{error}")
            return False

        if not os.path.isfile(project["source_file"]):
            if project["source_url"]:
                if not allow_source_redownload:
                    dialog = Gtk.MessageDialog(
                        transient_for=self,
                        flags=0,
                        message_type=Gtk.MessageType.QUESTION,
                        buttons=Gtk.ButtonsType.YES_NO,
                        text="La source du projet est introuvable.",
                    )
                    dialog.format_secondary_text(
                        f"{project['source_file']}\n\n"
                        "Souhaitez-vous la retélécharger depuis cette URL ?\n"
                        f"{project['source_url']}"
                    )
                    response = dialog.run()
                    dialog.destroy()
                    if response != Gtk.ResponseType.YES:
                        return False
            else:
                self.show_error(
                    "Le fichier audio source du projet est introuvable :\n"
                    f"{project['source_file']}\n"
                    "Replacez le fichier à cet emplacement ou choisissez un autre projet."
                )
                return False

        project["project_path"] = os.path.abspath(filepath)
        self.stop_audio_preview()
        self.cancel_requested = False
        self.set_buttons_sensitive(False)
        self.set_progress(pulse=True, status="Chargement du projet et de l'onde sonore...")
        threading.Thread(target=self._load_project_data, args=(project,), daemon=True).start()
        return True

    def _validate_project(self, project, filepath):
        if not isinstance(project, dict):
            raise ValueError("Le contenu JSON doit être un objet de projet.")
        if type(project.get("format_version")) is not int or project["format_version"] != 1:
            raise ValueError(f"Version de projet non prise en charge : {project.get('format_version')!r}.")

        source_file = project.get("source_file")
        if not isinstance(source_file, str) or not source_file.strip():
            raise ValueError("Le chemin du fichier audio source est absent ou invalide.")
        source_file = os.path.expanduser(source_file)
        if not os.path.isabs(source_file):
            source_file = os.path.abspath(os.path.join(os.path.dirname(filepath), source_file))

        source_mode = project.get("source_mode", "local")
        if not isinstance(source_mode, str) or source_mode not in ("url", "local"):
            raise ValueError(f"Mode de source non pris en charge : {source_mode!r}.")
        source_url = project.get("source_url", "")
        if not isinstance(source_url, str):
            raise ValueError("L'URL de la source du projet doit être du texte.")
        source_url = source_url.strip()
        browser_cookies = project.get(
            "browser_cookies", BROWSER_COOKIE_CHOICES[0]
        )
        if browser_cookies not in BROWSER_COOKIE_CHOICES:
            raise ValueError(
                f"Option de cookies du navigateur non prise en charge : "
                f"{browser_cookies!r}."
            )

        if "output_dir" in project:
            output_dir = project["output_dir"]
            if not isinstance(output_dir, str):
                raise ValueError("Le dossier de sortie du projet doit être du texte.")
        else:
            output_dir = os.path.join(os.path.expanduser("~"), "Musique", "Concerts")

        metadata = project.get("metadata")
        if not isinstance(metadata, dict):
            raise ValueError("Les métadonnées du projet sont absentes ou invalides.")
        for field in ("artist", "album", "year"):
            if not isinstance(metadata.get(field), str):
                raise ValueError(f"La métadonnée « {field} » doit être du texte.")
        export_format = metadata.get("export_format")
        if export_format not in EXPORT_FORMATS:
            raise ValueError(f"Format d'export non pris en charge : {export_format!r}.")
        for field in ("fade", "normalize"):
            if type(metadata.get(field)) is not bool:
                raise ValueError(f"L'option « {field} » doit être booléenne.")
        trim_silence = metadata.get("trim_silence", False)
        if type(trim_silence) is not bool:
            raise ValueError("L'option « trim_silence » doit être booléenne.")
        metadata["trim_silence"] = trim_silence
        mastering_preset = metadata.get("mastering_preset", MASTERING_PRESETS[0])
        if mastering_preset not in MASTERING_PRESETS:
            raise ValueError(
                f"Préréglage de mastering non pris en charge : {mastering_preset!r}."
            )
        metadata["mastering_preset"] = mastering_preset

        cover_path = project.get("cover_path")
        if cover_path is not None:
            if not isinstance(cover_path, str) or not cover_path.strip():
                raise ValueError("Le chemin de la pochette est invalide.")
            cover_path = os.path.expanduser(cover_path)
            if not os.path.isabs(cover_path):
                cover_path = os.path.abspath(os.path.join(os.path.dirname(filepath), cover_path))

        cover_bytes = None
        cover_base64 = project.get("cover_base64")
        if cover_base64 is not None:
            if not isinstance(cover_base64, str):
                raise ValueError("Les données Base64 de la pochette doivent être du texte.")
            try:
                cover_bytes = base64.b64decode(cover_base64, validate=True)
            except (binascii.Error, ValueError):
                raise ValueError("Les données Base64 de la pochette sont invalides.") from None
            if not cover_bytes:
                raise ValueError("La pochette intégrée au projet est vide.")

        cover_crop_offset = project.get("cover_crop_offset", 0.0)
        cover_crop_offset_y = project.get("cover_crop_offset_y", 0.0)
        cover_zoom = project.get("cover_zoom", 1.0)
        for field, value in (
            ("cover_crop_offset", cover_crop_offset),
            ("cover_crop_offset_y", cover_crop_offset_y),
            ("cover_zoom", cover_zoom),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
            ):
                raise ValueError(f"Le paramètre « {field} » de la pochette est invalide.")
        try:
            cover_crop_offset = float(cover_crop_offset)
            cover_crop_offset_y = float(cover_crop_offset_y)
            cover_zoom = float(cover_zoom)
        except (OverflowError, ValueError):
            raise ValueError("Les paramètres de cadrage de la pochette sont invalides.") from None
        if not all(
            math.isfinite(value)
            for value in (
                cover_crop_offset,
                cover_crop_offset_y,
                cover_zoom,
            )
        ):
            raise ValueError("Les paramètres de cadrage de la pochette sont invalides.")
        if not -1.0 <= cover_crop_offset <= 1.0:
            raise ValueError("Le cadrage horizontal de la pochette est hors limites.")
        if not -1.0 <= cover_crop_offset_y <= 1.0:
            raise ValueError("Le cadrage vertical de la pochette est hors limites.")
        if not 1.0 <= cover_zoom <= 2.0:
            raise ValueError("Le zoom de la pochette doit être compris entre 1.0 et 2.0.")

        raw_segments = project.get("segments")
        if not isinstance(raw_segments, list):
            raise ValueError("La liste des pistes est absente ou invalide.")
        segments = []
        for index, segment in enumerate(raw_segments, 1):
            if not isinstance(segment, dict):
                raise ValueError(f"La piste {index} est invalide.")
            start = segment.get("start")
            end = segment.get("end")
            title = segment.get("title")
            enabled = segment.get("enabled", True)
            if (
                isinstance(start, bool)
                or not isinstance(start, (int, float))
                or isinstance(end, bool)
                or not isinstance(end, (int, float))
                or not isinstance(title, str)
                or type(enabled) is not bool
            ):
                raise ValueError(f"Les données de la piste {index} sont invalides.")
            try:
                start = float(start)
                end = float(end)
            except (OverflowError, ValueError):
                raise ValueError(f"Les données de la piste {index} sont invalides.") from None
            if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
                raise ValueError(f"Les données de la piste {index} sont invalides.")
            segments.append((float(start), float(end), title, enabled))

        raw_markers = project.get("markers", [])
        if not isinstance(raw_markers, list):
            raise ValueError("La liste des marqueurs du projet est invalide.")
        markers = []
        for index, marker in enumerate(raw_markers, 1):
            if (
                isinstance(marker, bool)
                or not isinstance(marker, (int, float))
            ):
                raise ValueError(f"Le marqueur {index} est invalide.")
            try:
                marker = float(marker)
            except (OverflowError, ValueError):
                raise ValueError(f"Le marqueur {index} est invalide.") from None
            if not math.isfinite(marker) or marker < 0:
                raise ValueError(f"Le marqueur {index} est invalide.")
            markers.append(marker)

        return {
            "source_file": source_file,
            "source_mode": source_mode,
            "source_url": source_url,
            "browser_cookies": browser_cookies,
            "output_dir": output_dir,
            "metadata": metadata,
            "cover_path": cover_path,
            "cover_bytes": cover_bytes,
            "cover_crop_offset": cover_crop_offset,
            "cover_crop_offset_y": cover_crop_offset_y,
            "cover_zoom": cover_zoom,
            "segments": segments,
            "markers": self._normalize_markers(markers),
        }

    def _load_project_data(self, project):
        try:
            ffmpeg_bin, ffprobe_bin = self.ensure_ffmpeg()
            if not os.path.isfile(project["source_file"]) and project["source_url"]:
                self._restoring_project_data = True
                try:
                    downloaded_file = self.download_from_url(
                        self.get_ytdlp_executable(),
                        ffmpeg_bin,
                        project["source_url"],
                        update_cover=False,
                        browser_cookies=project["browser_cookies"],
                    )
                finally:
                    self._restoring_project_data = False
                if not downloaded_file or not os.path.isfile(downloaded_file):
                    raise RuntimeError("Le téléchargement n'a produit aucun fichier audio exploitable.")
                project["source_file"] = downloaded_file

            duration = self.get_duration(ffprobe_bin, project["source_file"])
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError("La durée du fichier audio source est invalide.")
            self.total_duration = duration
            self.set_progress(pulse=True, status="Génération de l'onde sonore...")
            waveform_peaks = self.compute_waveform(ffmpeg_bin, project["source_file"], num_bins=12000)
            self.set_progress(pulse=False)
            if not waveform_peaks:
                raise RuntimeError("Impossible de générer l'onde sonore depuis le fichier audio source.")
            adjusted_segments = []
            for start, end, title, enabled in project["segments"]:
                if start >= duration:
                    raise ValueError("Une piste du projet dépasse la durée du fichier audio source.")
                if end > duration:
                    end = duration
                adjusted_segments.append((start, end, title, enabled))
            project["segments"] = adjusted_segments
            project["markers"] = self._normalize_markers(
                project["markers"], duration
            )
            if project["cover_bytes"] is not None:
                restored_cover_path = os.path.join(self.temp_dir, "cover_restored.jpg")
                with open(restored_cover_path, "wb") as cover_file:
                    cover_file.write(project["cover_bytes"])
                try:
                    GdkPixbuf.Pixbuf.new_from_file(restored_cover_path)
                except GLib.Error as error:
                    raise ValueError("La pochette intégrée au projet n'est pas une image valide.") from error
                project["restored_cover_path"] = restored_cover_path
            GLib.idle_add(self._apply_loaded_project, project, duration, waveform_peaks)
        except Exception as error:
            self.set_progress(0.0, "Erreur de chargement du projet", False)
            self.show_error(f"Impossible de charger le projet :\n{error}")
        finally:
            self.set_buttons_sensitive(True)

    def _apply_loaded_project(self, project, duration, waveform_peaks):
        self._metadata_autofill_generation += 1
        self._autosave_suspended = True
        metadata = project["metadata"]
        self.stop_audio_preview()
        self.current_target_file = project["source_file"]
        loaded_project_path = os.path.abspath(project["project_path"])
        if self.current_project_path != loaded_project_path:
            self.web_cover_candidates.clear()
        self.current_project_path = (
            None
            if loaded_project_path == os.path.abspath(self._autosave_path)
            else loaded_project_path
        )
        if project["source_mode"] == "url":
            self.cached_url = project["source_url"]
            self.cached_downloaded_file = self.current_target_file
        else:
            self.cached_url = None
            self.cached_downloaded_file = None
        self.cached_video_info = None
        self.entry_file.set_text(self.current_target_file)
        self.entry_url.set_text(project["source_url"])
        self.combo_cookies.set_active(
            BROWSER_COOKIE_CHOICES.index(project["browser_cookies"])
        )
        self.entry_out.set_text(project["output_dir"])
        self.source_stack.set_visible_child_name(
            "url" if project["source_mode"] == "url" else "file"
        )
        self.entry_artist.set_text(metadata["artist"])
        self.entry_album.set_text(metadata["album"])
        self._year_manually_modified = bool(metadata["year"].strip())
        self._setting_year_programmatically = True
        try:
            self.entry_year.set_text(metadata["year"])
        finally:
            self._setting_year_programmatically = False
        self.combo_fmt.set_active(EXPORT_FORMATS.index(metadata["export_format"]))
        self.chk_fade.set_active(metadata["fade"])
        self.chk_norm.set_active(metadata["normalize"])
        self.chk_trim_silence.set_active(metadata["trim_silence"])
        self.combo_mastering.set_active(
            MASTERING_PRESETS.index(metadata["mastering_preset"])
        )
        cover_path = project.get("restored_cover_path")
        if not (cover_path and os.path.isfile(cover_path)):
            cover_path = project["cover_path"]
        self.current_cover_path = None
        self.cover_crop_offset = project["cover_crop_offset"]
        self.cover_crop_offset_y = project["cover_crop_offset_y"]
        self.cover_zoom = project["cover_zoom"]
        self._last_analyzed_source = (
            None
            if loaded_project_path == os.path.abspath(self._autosave_path)
            else self._source_identity(
                project["source_mode"],
                project["source_url"],
                project["source_file"],
            )
        )
        self._autosave_session_restored = (
            loaded_project_path == os.path.abspath(self._autosave_path)
        )
        self._apply_cover_preview(
            cover_path if cover_path and os.path.isfile(cover_path) else None,
            reset_crop=False,
        )
        self.total_duration = duration
        self.waveform_peaks = waveform_peaks
        self.detected_segments = list(project["segments"])
        self.markers = list(project["markers"])
        self._last_added_marker = None
        self.undo_stack.clear()
        self.last_wave_click_time = None
        self.hover_snap_time = None
        self.selected_track_idx = -1
        self.wave_zoom_mode = False
        self.wave_zoom = 1.0
        self.wave_offset = 0.0
        self.btn_wave_zoom.set_active(False)
        self._update_wave_zoom_label()
        self._populate_tree(self.detected_segments, duration)
        self.set_progress(1.0, f"Projet chargé : {len(self.detected_segments)} pistes.", False)
        self.set_buttons_sensitive(True)
        self._autosave_suspended = False

    def on_browse_output(self, widget):
        d = Gtk.FileChooserDialog(title="Dossier sortie", parent=self, action=Gtk.FileChooserAction.SELECT_FOLDER)
        d.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        if d.run() == Gtk.ResponseType.OK:
            self.entry_out.set_text(d.get_filename())
        d.destroy()

    def on_open_folder_clicked(self, widget):
        t = self.last_output_folder or self.entry_out.get_text().strip()
        if os.path.isdir(t):
            subprocess.Popen(["xdg-open", t])

    def show_error(self, msg):
        GLib.idle_add(self._dlg, Gtk.MessageType.ERROR, "Erreur", msg)

    def show_video_download_error(self, msg):
        GLib.idle_add(self._show_video_download_error_dialog, msg)

    def _show_video_download_error_dialog(self, msg):
        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=0,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.NONE,
            text="Erreur de téléchargement",
        )
        dialog.format_secondary_text(msg)
        dialog.add_button("Fermer", Gtk.ResponseType.CLOSE)
        repair_button = dialog.add_button(
            "🔄 Réparer maintenant", Gtk.ResponseType.APPLY
        )
        repair_button.get_style_context().add_class("suggested-action")
        response = dialog.run()
        dialog.destroy()
        if response == Gtk.ResponseType.APPLY:
            self.on_update_ytdlp_clicked(None)
        return False

    def _position_desktop_button(self):
        settings = Gtk.Settings.get_default()
        layout = (
            settings.get_property("gtk-decoration-layout")
            if settings is not None
            else None
        )
        if not layout:
            layout = self.header_bar.get_decoration_layout()
        layout = layout or ""
        _, separator, right_layout = layout.partition(":")
        window_buttons_on_right = layout.startswith(":") or (
            bool(separator)
            and any(
                button in {item.strip() for item in right_layout.split(",")}
                for button in ("close", "maximize", "minimize")
            )
        )

        is_system_install = os.path.abspath(__file__).startswith(
            ("/usr/share/", "/usr/local/share/")
        )

        if self.btn_add_desktop_entry.get_parent() is self.header_bar:
            self.header_bar.remove(self.btn_add_desktop_entry)
        if not is_system_install:
            if window_buttons_on_right:
                self.header_bar.pack_start(self.btn_add_desktop_entry)
            else:
                self.header_bar.pack_end(self.btn_add_desktop_entry)
            self.btn_add_desktop_entry.show()
        else:
            self.btn_add_desktop_entry.hide()

        if self.btn_app_menu.get_parent() is self.header_bar:
            self.header_bar.remove(self.btn_app_menu)
        if window_buttons_on_right:
            self.header_bar.pack_end(self.btn_app_menu)
        else:
            self.header_bar.pack_start(self.btn_app_menu)
        self.btn_app_menu.show()

    def _on_decoration_layout_changed(self, _settings, _property):
        self._position_desktop_button()

    def _desktop_exec_argument(self, value):
        escaped = value.replace("%", "%%")
        for character in ('\\', '"', '$', '`'):
            escaped = escaped.replace(character, f"\\{character}")
        return f'"{escaped}"'

    def on_add_desktop_entry_clicked(self, _widget):
        if platform.system() != "Linux":
            self.show_error("L'ajout au menu des applications est disponible sous Linux.")
            return

        appimage_path = os.environ.get("APPIMAGE")
        if appimage_path:
            executable_args = [
                os.path.abspath(os.path.expanduser(appimage_path))
            ]
        elif getattr(sys, "frozen", False):
            executable_args = [os.path.abspath(sys.executable)]
        else:
            executable_args = [
                os.path.abspath(sys.executable),
                os.path.abspath(__file__),
            ]
        if not os.path.isfile(executable_args[0]) or not os.access(
            executable_args[0], os.X_OK
        ):
            self.show_error(
                f"L'exécutable ConcertSplitter est introuvable ou non exécutable :\n"
                f"{executable_args[0]}"
            )
            return

        base_dir = os.path.dirname(os.path.abspath(__file__))
        icon_candidates = [
            os.path.join(base_dir, "concertsplitter.png"),
            os.path.join(os.environ.get("APPDIR", ""), "concertsplitter.png"),
            "concertsplitter.png",
        ]
        icon_source = next(
            (path for path in icon_candidates if os.path.isfile(path)),
            None,
        )
        if icon_source is None:
            self.show_error(
                "Impossible de trouver l'icône concertsplitter.png nécessaire "
                "à la création du raccourci."
            )
            return

        share_dir = os.path.join(os.path.expanduser("~"), ".local", "share")
        icon_dir = os.path.join(share_dir, "icons")
        applications_dir = os.path.join(share_dir, "applications")
        icon_path = os.path.join(icon_dir, "concertsplitter.png")
        desktop_path = os.path.join(
            applications_dir, "concertsplitter.desktop"
        )
        exec_command = " ".join(
            self._desktop_exec_argument(argument)
            for argument in executable_args
        )
        desktop_entry = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=ConcertSplitter\n"
            "Comment=Découpeur de concerts audio et vidéo\n"
            f"Exec={exec_command} %U\n"
            "Icon=concertsplitter\n"
            "Terminal=false\n"
            "Categories=AudioVideo;Audio;AudioVideoEditing;\n"
        )

        try:
            os.makedirs(icon_dir, exist_ok=True)
            os.makedirs(applications_dir, exist_ok=True)
            shutil.copy2(icon_source, icon_path)
            with open(desktop_path, "w", encoding="utf-8") as desktop_file:
                desktop_file.write(desktop_entry)
        except OSError as error:
            self.show_error(
                f"Impossible d'ajouter le raccourci au menu des applications :\n{error}"
            )
            return

        self._dlg(
            Gtk.MessageType.INFO,
            "Raccourci ajouté",
            "ConcertSplitter est désormais disponible dans le menu « Son et vidéo ».\n\n"
            "Vous pouvez également l'épingler au tableau de bord.",
        )

    def _dlg(self, mtype, title, msg):
        d = Gtk.MessageDialog(transient_for=self, flags=0, message_type=mtype, buttons=Gtk.ButtonsType.OK, text=title)
        d.format_secondary_text(msg)
        d.run()
        d.destroy()

    def set_progress(self, frac=None, status=None, pulse=False):
        GLib.idle_add(self._upd_prog, frac, status, pulse)

    def _upd_prog(self, frac, status, pulse):
        if pulse:
            if self.pulse_timer_id is None:
                self.pulse_timer_id = GLib.timeout_add(80, lambda: (self.progressbar.pulse(), True)[1])
        else:
            if self.pulse_timer_id is not None:
                GLib.source_remove(self.pulse_timer_id)
                self.pulse_timer_id = None
            if frac is not None:
                self.progressbar.set_fraction(max(0.0, min(1.0, frac)))
        if status is not None:
            self.lbl_status.set_text(status)

    def set_buttons_sensitive(self, s):
        GLib.idle_add(self._set_btns, s)

    def _set_btns(self, s):
        has = bool(self.detected_segments)
        if s:
            self.btn_analyze.set_label("Analyser le concert")
            self.btn_analyze.get_style_context().remove_class("destructive-action")
            self.btn_analyze.get_style_context().add_class("suggested-action")
            self.btn_analyze.set_sensitive(True)
        else:
            self.btn_analyze.set_label("⏹ Arrêter l'analyse")
            self.btn_analyze.get_style_context().remove_class("suggested-action")
            self.btn_analyze.get_style_context().add_class("destructive-action")
            self.btn_analyze.set_sensitive(not self.cancel_requested)
        self.btn_choose_cover.set_sensitive(s)
        self.btn_web_cover.set_sensitive(s)
        self.btn_paste_cover.set_sensitive(s)
        self.btn_extract.set_sensitive(s and has)
        self.btn_clean_short.set_sensitive(s and has)
        self.btn_paste_list.set_sensitive(s and has)
        self.btn_undo.set_sensitive(s and bool(self.undo_stack))
        self.btn_wave_zoom.set_sensitive(s and self.selected_track_idx >= 0 and bool(self.waveform_peaks))
        self.btn_preview_cursor.set_sensitive(
            s and bool(self.current_target_file) and self.total_duration > 0
        )
        self._update_track_navigation_buttons(s)
        self.btn_open_folder.set_sensitive(s and bool(self.last_output_folder))
        self.btn_save_project.set_sensitive(s)
        self.btn_open_project.set_sensitive(s)
        if not s:
            for b in (self.btn_rename, self.btn_split, self.btn_merge, self.btn_delete, self.btn_clean_short, self.btn_preview_audio, self.btn_preview_end, self.btn_preview_cursor, self.btn_previous_track, self.btn_next_track, self.btn_start_minus, self.btn_start_plus, self.btn_end_minus, self.btn_end_plus):
                b.set_sensitive(False)

    def format_time(self, sec):
        sec = int(round(sec))
        h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
        return f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"

    def sanitize_filename(self, name):
        return re.sub(r'[\\/*?:"<>|]', "_", name).strip()

    def make_executable(self, fp):
        if platform.system() != "Windows":
            os.chmod(fp, os.stat(fp).st_mode | stat.S_IEXEC)

    def _get_deno_path(self):
        local_deno = os.path.join(self.app_data_dir, "deno")
        if os.path.isfile(local_deno) and os.access(local_deno, os.X_OK):
            return local_deno
        return shutil.which("deno")

    def _ensure_deno(self):
        deno_path = self._get_deno_path()
        if platform.system() != "Linux" or platform.machine().lower() not in (
            "x86_64",
            "amd64",
        ):
            return (
                "Deno disponible"
                if deno_path
                else "Deno non installé sur cette plateforme"
            )

        self.set_progress(pulse=True, status="Vérification de Deno...")
        request = urllib.request.Request(
            "https://api.github.com/repos/denoland/deno/releases/latest",
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "ConcertSplitter",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            release = json.load(response)
        latest_tag = release.get("tag_name") if isinstance(release, dict) else None
        latest_match = (
            re.search(r"\d+(?:\.\d+){1,2}", latest_tag)
            if isinstance(latest_tag, str)
            else None
        )
        if latest_match is None:
            raise RuntimeError("La dernière version de Deno est introuvable.")
        latest_version = tuple(
            int(part) for part in latest_match.group().split(".")
        )

        if deno_path:
            try:
                result = subprocess.run(
                    [deno_path, "--version"],
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=10,
                )
                current_match = re.search(
                    r"(?m)^deno\s+(\d+(?:\.\d+){1,2})\b",
                    result.stdout,
                )
                if current_match:
                    current_version = tuple(
                        int(part) for part in current_match.group(1).split(".")
                    )
                    if current_version >= latest_version:
                        return f"Deno déjà à jour ({current_match.group(1)})"
            except (OSError, subprocess.SubprocessError):
                logging.info("Deno existant inutilisable ; téléchargement d'une version à jour.")

        asset_name = "deno-x86_64-unknown-linux-gnu.zip"
        download_url = (
            "https://github.com/denoland/deno/releases/download/"
            f"{latest_tag}/{asset_name}"
        )
        self.set_progress(
            pulse=True, status=f"Téléchargement de Deno {latest_tag}..."
        )
        with tempfile.TemporaryDirectory(dir=self.app_data_dir, prefix=".deno-") as temp_dir:
            archive_path = os.path.join(temp_dir, asset_name)
            deno_temp_path = os.path.join(temp_dir, "deno")
            urllib.request.urlretrieve(download_url, archive_path)
            try:
                with zipfile.ZipFile(archive_path) as archive:
                    with archive.open("deno") as source, open(
                        deno_temp_path, "wb"
                    ) as destination:
                        shutil.copyfileobj(source, destination)
            except (KeyError, zipfile.BadZipFile) as error:
                raise RuntimeError(
                    "L'archive officielle de Deno est invalide."
                ) from error
            self.make_executable(deno_temp_path)
            os.replace(deno_temp_path, os.path.join(self.app_data_dir, "deno"))
        version_text = ".".join(str(part) for part in latest_version)
        return f"Deno mis à jour ({version_text})"

    def ensure_ffmpeg(self):
        if os.path.isfile(self.local_ffmpeg) and os.path.isfile(self.local_ffprobe):
            return self.local_ffmpeg, self.local_ffprobe
        if shutil.which("ffmpeg") and shutil.which("ffprobe"):
            return shutil.which("ffmpeg"), shutil.which("ffprobe")
        self.set_progress(pulse=True, status="Téléchargement initial de FFmpeg...")
        arch = "linuxarm64" if "arm" in platform.machine().lower() or "aarch64" in platform.machine().lower() else "linux64"
        arc = f"ffmpeg-master-latest-{arch}-gpl.tar.xz"
        url = "https://github.com" + "/BtbN/FFmpeg-Builds/releases/download/latest/" + arc
        tmp = os.path.join(self.app_data_dir, arc)
        urllib.request.urlretrieve(url, tmp)
        with tarfile.open(tmp, "r:xz") as tar:
            for m in tar.getmembers():
                b = os.path.basename(m.name)
                if b in ("ffmpeg", "ffprobe") and m.isfile():
                    tgt = self.local_ffmpeg if b == "ffmpeg" else self.local_ffprobe
                    with tar.extractfile(m) as src, open(tgt, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    self.make_executable(tgt)
        os.remove(tmp)
        return self.local_ffmpeg, self.local_ffprobe

    def get_ytdlp_executable(self, force=False):
        if not force:
            if os.path.isfile(self.local_ytdlp):
                return self.local_ytdlp
            if shutil.which("yt-dlp"):
                return shutil.which("yt-dlp")
        bname = "yt-dlp_linux_aarch64" if "aarch64" in platform.machine().lower() else "yt-dlp_linux"
        url = "https://github.com" + "/yt-dlp/yt-dlp/releases/latest/download/" + bname
        self.set_progress(pulse=True, status=f"Téléchargement de {bname}...")
        urllib.request.urlretrieve(url, self.local_ytdlp)
        self.make_executable(self.local_ytdlp)
        return self.local_ytdlp

    def on_update_ytdlp_clicked(self, widget):
        self.set_buttons_sensitive(False)
        threading.Thread(target=self._run_update_ytdlp, daemon=True).start()

    def _run_update_ytdlp(self):
        try:
            self.get_ytdlp_executable(True)
            deno_status = self._ensure_deno()
            self.set_progress(
                1.0,
                f"Moteur yt-dlp mis à jour ; {deno_status}.",
                False,
            )
        except Exception as e:
            self.set_progress(0.0, "Erreur lors de la mise à jour", False)
            self.show_error(f"Impossible de mettre à jour le moteur :\n{e}")
        finally:
            self.set_buttons_sensitive(True)

    def get_duration(self, ffprobe_bin, fp):
        res = subprocess.run([ffprobe_bin, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", fp], capture_output=True, text=True)
        try:
            duration = float(res.stdout.strip())
        except (AttributeError, TypeError, ValueError) as error:
            raise RuntimeError(
                "Impossible de lire la durée du fichier multimédia."
            ) from error
        if not math.isfinite(duration):
            raise RuntimeError(
                "Impossible de lire la durée du fichier multimédia."
            )
        return duration

    def _find_embedded_streams(self, page_url):
        request = urllib.request.Request(
            page_url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                )
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                page_bytes = response.read()
                charset = response.headers.get_content_charset()
        except (OSError, ValueError) as error:
            raise RuntimeError(
                "Impossible de lire la page Web pour y rechercher un flux vidéo.\n"
                "Collez directement l'URL .m3u8 depuis l'onglet Réseau (F12) "
                f"du navigateur.\n\nDétail : {error}"
            ) from error

        try:
            page_html = page_bytes.decode(charset or "utf-8", errors="replace")
        except LookupError:
            page_html = page_bytes.decode("utf-8", errors="replace")
        normalized_html = html.unescape(
            page_html.replace("\\/", "/")
            .replace("\\u002F", "/")
            .replace("\\u002f", "/")
        )

        metadata_parser = _EmbeddedPageParser()
        metadata_parser.feed(normalized_html)
        metadata_parser.close()
        streams = []
        seen_streams = set()
        for match in EMBEDDED_MANIFEST_RE.finditer(normalized_html):
            candidate = match.group("url").rstrip("),;]}")
            stream_url = urllib.parse.urljoin(page_url, candidate)
            parsed_url = urllib.parse.urlsplit(stream_url)
            if (
                parsed_url.scheme.lower() not in ("http", "https")
                or not parsed_url.netloc
                or not parsed_url.path.lower().endswith((".m3u8", ".mpd"))
                or stream_url in seen_streams
            ):
                continue
            seen_streams.add(stream_url)
            streams.append(stream_url)
        return streams, metadata_parser.get_title()

    def _should_find_embedded_stream(self, url, returncode, output, media_files):
        if urllib.parse.urlsplit(url).path.lower().endswith((".m3u8", ".mpd")):
            return False
        no_video_error = re.search(
            r"\bno\s+(?:suitable\s+)?videos?\b"
            r"|\b(?:could not|unable to)\s+find\s+(?:a\s+)?video\b"
            r"|\bvideo\s+(?:was\s+)?not found\b",
            output,
            re.IGNORECASE,
        )
        return (
            "unsupported url" in output.lower()
            or no_video_error is not None
            or (returncode == 0 and not media_files)
        )

    def download_from_url(
        self,
        ytdlp_bin,
        ffmpeg_bin,
        url,
        update_cover=True,
        browser_cookies=BROWSER_COOKIE_CHOICES[0],
    ):
        if self.cached_url == url and self.cached_downloaded_file and os.path.isfile(self.cached_downloaded_file):
            return self.cached_downloaded_file
        video_info = None
        deno_path = self._get_deno_path()
        browser_name = browser_cookies.partition(":")[2].strip().lower()
        for f in os.listdir(self.temp_dir):
            os.remove(os.path.join(self.temp_dir, f))
        self.set_progress(0.0, "Connexion à la plateforme...", pulse=True)
        total_video_duration = 0.0

        def duration_from_info(info):
            duration = (info.get("duration") or 0) if isinstance(info, dict) else 0
            try:
                duration = float(duration)
            except (TypeError, ValueError, OverflowError):
                return 0.0
            return duration if math.isfinite(duration) and duration > 0 else 0.0

        def extract_video_info(target_url, referer=None):
            self.set_progress(
                pulse=True, status="Récupération des informations vidéo..."
            )
            command = [
                ytdlp_bin,
                "--no-playlist",
                "--skip-download",
                "--dump-single-json",
                "--quiet",
                "--no-warnings",
            ]
            if deno_path:
                command.extend(["--js-runtimes", f"deno:{deno_path}"])
            if browser_name:
                command.extend(["--cookies-from-browser", browser_name])
            if referer:
                command.extend(["--referer", referer])
            command.append(target_url)
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                start_new_session=(platform.system() != "Windows"),
            )
            self.active_process = process
            output_lines = []
            found_info = None
            for line in process.stdout:
                output_lines.append(line)
                if self.cancel_requested:
                    break
                for record in line.replace("\r", "\n").splitlines():
                    try:
                        parsed_info = json.loads(record.strip())
                    except json.JSONDecodeError:
                        continue
                    if isinstance(parsed_info, dict):
                        found_info = parsed_info
            process.wait()
            self.active_process = None
            if self.cancel_requested:
                raise InterruptedError("Analyse annulée par l'utilisateur.")
            if process.returncode != 0:
                self._raise_browser_cookie_error(
                    "\n".join(output_lines), browser_cookies
                )
            if process.returncode != 0 or found_info is None:
                logging.debug(
                    "yt-dlp n'a pas fourni de métadonnées avant le téléchargement : %s",
                    "".join(output_lines).strip(),
                )
            return found_info

        def run_ytdlp(target_url, referer=None):
            command = [
                ytdlp_bin,
                "--ffmpeg-location",
                os.path.dirname(ffmpeg_bin),
                "-f",
                "bestaudio/best",
            ]
            if deno_path:
                command.extend(["--js-runtimes", f"deno:{deno_path}"])
            if browser_name:
                command.extend(["--cookies-from-browser", browser_name])
            if self._restoring_project_data:
                command.append("--no-write-thumbnail")
            else:
                command.extend(
                    [
                        "--embed-chapters",
                        "--write-thumbnail",
                        "--convert-thumbnails",
                        "jpg",
                    ]
                )
            command.extend(
                [
                    "--no-playlist",
                    "--newline",
                    "-o",
                    os.path.join(self.temp_dir, "%(title)s.%(ext)s"),
                ]
            )
            if referer:
                command.extend(["--referer", referer])
            command.append(target_url)

            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env={**os.environ, "PYTHONUNBUFFERED": "1"},
                start_new_session=(platform.system() != "Windows"),
            )
            self.active_process = process
            output_lines = []
            found_video_info = None

            def process_record(record):
                nonlocal found_video_info
                if self.cancel_requested or not record:
                    return
                output_lines.append(record)
                stripped_line = record.strip()
                if stripped_line.startswith("{") and stripped_line.endswith("}"):
                    try:
                        parsed_info = json.loads(stripped_line)
                    except json.JSONDecodeError:
                        logging.warning(
                            "Impossible de décoder les métadonnées JSON de yt-dlp."
                        )
                    else:
                        if isinstance(parsed_info, dict):
                            found_video_info = parsed_info

                progress = re.search(r"(\d+(?:\.\d+)?)%", record)
                if "[download]" in record and progress:
                    pct = float(progress.group(1))
                    self.set_progress(
                        pct / 100.0,
                        record.replace("[download]", "Téléchargement :").strip(),
                        False,
                    )
                    return

                ffmpeg_time = re.search(
                    r"\btime=(\d+):(\d{2}):(\d{2}(?:\.\d+)?)", record
                )
                if ffmpeg_time:
                    hours, minutes, seconds = ffmpeg_time.groups()
                    elapsed_seconds = (
                        int(hours) * 3600 + int(minutes) * 60 + float(seconds)
                    )
                    elapsed_label = (
                        f"{int(elapsed_seconds) // 60:02d}:"
                        f"{int(elapsed_seconds) % 60:02d}"
                    )
                    if total_video_duration > 0:
                        fraction = min(
                            0.99, max(0.0, elapsed_seconds / total_video_duration)
                        )
                        total_label = (
                            f"{int(total_video_duration) // 60:02d}:"
                            f"{int(total_video_duration) % 60:02d}"
                        )
                        self.set_progress(
                            fraction,
                            f"Téléchargement du flux : "
                            f"{round(fraction * 100)} % "
                            f"({elapsed_label} / {total_label})",
                            False,
                        )
                    else:
                        self.set_progress(
                            status=f"Téléchargement du flux : "
                            f"{elapsed_label} récupérés...",
                            pulse=True,
                        )
                    return

                fragment = re.search(
                    r"\bfrag(?:ments?)?\s*(?::\s*)?(\d+)\s*(?:/|of)\s*(\d+)",
                    record,
                    re.IGNORECASE,
                )
                if fragment and int(fragment.group(2)) > 0:
                    completed = int(fragment.group(1))
                    total = int(fragment.group(2))
                    fraction = min(1.0, completed / total)
                    self.set_progress(
                        fraction,
                        f"Téléchargement : {round(fraction * 100)} % "
                        f"(fragment {completed}/{total})",
                        False,
                    )
                    return

            for line in process.stdout:
                for record in line.replace("\r", "\n").splitlines():
                    process_record(record)
            process.wait()
            self.active_process = None
            if self.cancel_requested:
                raise InterruptedError("Analyse annulée par l'utilisateur.")
            if process.returncode != 0:
                self._raise_browser_cookie_error(
                    "\n".join(output_lines), browser_cookies
                )
                raise VideoDownloadError(
                    "Échec du téléchargement par yt-dlp.\n\n"
                    f"Détail : {''.join(output_lines).strip()}"
                )
            return process.returncode, found_video_info, "\n".join(output_lines)

        def downloaded_media_files():
            return [
                os.path.join(self.temp_dir, name)
                for name in os.listdir(self.temp_dir)
                if os.path.isfile(os.path.join(self.temp_dir, name))
                and not name.lower().endswith(
                    (".jpg", ".jpeg", ".png", ".webp")
                )
            ]

        video_info = extract_video_info(url)
        total_video_duration = duration_from_info(video_info)
        self.set_progress(
            pulse=True, status="Téléchargement et extraction audio..."
        )
        returncode, downloaded_info, output = run_ytdlp(url)
        if downloaded_info:
            video_info = downloaded_info
            if total_video_duration <= 0:
                total_video_duration = duration_from_info(downloaded_info)
        media_files = downloaded_media_files()
        if self._should_find_embedded_stream(
            url, returncode, output, media_files
        ):
            self.set_progress(
                pulse=True,
                status="Recherche d'un flux vidéo intégré dans la page...",
            )
            embedded_streams, page_title = self._find_embedded_streams(url)
            if not embedded_streams:
                raise RuntimeError(
                    "Aucun flux vidéo intégré (.m3u8 ou .mpd) n'a été trouvé "
                    "dans cette page. Collez directement l'URL .m3u8 depuis "
                    "l'onglet Réseau (F12) du navigateur."
                )

            last_stream_error = ""
            for stream_url in embedded_streams:
                for name in os.listdir(self.temp_dir):
                    path = os.path.join(self.temp_dir, name)
                    if os.path.isfile(path):
                        os.remove(path)
                stream_info = extract_video_info(stream_url, referer=url)
                stream_duration = duration_from_info(stream_info)
                if stream_duration > 0:
                    total_video_duration = stream_duration
                self.set_progress(
                    pulse=True,
                    status="Téléchargement du flux vidéo intégré...",
                )
                returncode, stream_video_info, output = run_ytdlp(
                    stream_url, referer=url
                )
                media_files = downloaded_media_files()
                if returncode == 0 and media_files:
                    video_info = stream_video_info or stream_info or video_info
                    if total_video_duration <= 0:
                        total_video_duration = duration_from_info(video_info)
                    break
                last_stream_error = output.strip()
            else:
                detail = (
                    f"\n\nDétail : {last_stream_error}"
                    if last_stream_error
                    else ""
                )
                raise VideoDownloadError(
                    "Échec du téléchargement du flux vidéo intégré.\n"
                    f"Vérifiez le lien.{detail}"
                )

            if not isinstance(video_info, dict):
                video_info = {}
            if (
                page_title
                and not (
                    isinstance(video_info.get("title"), str)
                    and video_info["title"].strip()
                )
            ):
                video_info["title"] = page_title
        elif returncode != 0:
            raise VideoDownloadError(
                "Échec du téléchargement.\nVérifiez le lien.\n\n"
                f"Détail : {output.strip()}"
            )
        elif not media_files:
            raise RuntimeError(
                "yt-dlp n'a téléchargé aucun fichier vidéo exploitable."
            )

        audio_f, thumb_f = None, None
        for f in os.listdir(self.temp_dir):
            fp = os.path.join(self.temp_dir, f)
            if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                thumb_f = fp
            else:
                audio_f = fp
        if thumb_f and update_cover:
            self.update_cover_preview(thumb_f)
        self.cached_url, self.cached_downloaded_file = url, audio_f
        self.cached_video_info = video_info
        return audio_f

    def _raise_browser_cookie_error(self, output, browser_cookies):
        if browser_cookies == BROWSER_COOKIE_CHOICES[0]:
            return
        normalized_output = output.lower()
        browser_name = browser_cookies.partition(":")[2].strip().lower()
        cookie_or_browser_error = (
            "cookie" in normalized_output or browser_name in normalized_output
        )
        access_error = any(
            message in normalized_output
            for message in (
                "locked",
                "no such file",
                "not found",
                "could not find",
                "couldn't find",
                "failed to find",
                "could not copy",
                "permission denied",
                "unable to open",
                "failed to open",
                "failed to decrypt",
                "could not decrypt",
            )
        )
        if cookie_or_browser_error and access_error:
            browser_label = browser_cookies.partition(":")[2].strip()
            raise VideoDownloadError(
                f"Impossible d'accéder aux cookies de {browser_label}. "
                "Vérifiez que le navigateur et son profil sont installés, "
                "fermez complètement le navigateur s'il verrouille ses cookies, "
                "puis réessayez."
            )

    def _update_summary_label(self, segs=None, total_dur=None):
        segs = self.detected_segments if segs is None else segs
        total_dur = self.total_duration if total_dur is None else total_dur
        self.lbl_summary.set_markup(
            f"<span foreground='#2e7d32'><b>{len(segs)} pistes</b> • Total : {self.format_time(total_dur)}</span>"
            if segs
            else "<span foreground='#c62828'>Aucune piste détectée</span>"
        )

    def _populate_tree(self, segs, total_dur):
        self.liststore.clear()
        for i, (s, e, t, enabled) in enumerate(segs, 1):
            self.liststore.append(
                [enabled, f"{i:02d}", t, self.format_time(s), self.format_time(e), self.format_time(e - s)]
            )
        self._update_summary_label(segs, total_dur)
        if hasattr(self, "wave_area"):
            self.refresh_waveform_image()
        if self.detected_segments:
            self._schedule_autosave()
        elif not self._autosave_suspended and self.current_target_file:
            self._clear_autosave_file()

    def _source_identity(self, source_mode, source_url, source_file):
        source = source_url.strip() if source_mode == "url" else source_file.strip()
        if not source:
            return None
        if source_mode != "url":
            source = os.path.normcase(
                os.path.abspath(os.path.expanduser(source))
            )
        return source_mode, source

    def on_analyze_clicked(self, widget):
        if self.btn_analyze.get_label().startswith("⏹"):
            self.cancel_requested = True
            self.btn_analyze.set_sensitive(False)
            self.set_progress(pulse=True, status="Arrêt en cours...")
            if self.active_process and self.active_process.poll() is None:
                self._terminate_process_group(self.active_process)
            return

        source_mode = self.source_stack.get_visible_child_name()
        source_url = self.entry_url.get_text().strip()
        source_file = self.entry_file.get_text().strip()
        if (
            source_mode == "file"
            and source_file.lower().endswith(".csplit.json")
            and os.path.isfile(source_file)
        ):
            self.open_project_from_path(source_file)
            return

        self.stop_audio_preview()
        self.cancel_requested = False
        self.detected_segments = []
        self.markers = []
        self._last_added_marker = None
        self.undo_stack = []
        self.waveform_peaks = []
        self.last_wave_click_time = None
        self.hover_snap_time = None
        self.selected_track_idx = -1
        self.wave_zoom_mode = False
        self.wave_zoom = 1.0
        self.wave_offset = 0.0
        if self.btn_wave_zoom.get_active():
            self.btn_wave_zoom.set_active(False)
        self._update_wave_zoom_label()
        self.dragging_edge = None
        self.hover_edge = None
        source_identity = self._source_identity(
            source_mode, source_url, source_file
        )
        if (
            source_identity is not None
            and source_identity != self._last_analyzed_source
        ):
            self.web_cover_candidates.clear()
        source_changed = (
            source_identity is not None
            and (
                (
                    self._last_analyzed_source is not None
                    and source_identity != self._last_analyzed_source
                )
                or self._autosave_session_restored
            )
        )
        if source_changed:
            self.entry_artist.set_text("")
            self.entry_album.set_text("")
            self._year_manually_modified = False
            self._setting_year_programmatically = True
            try:
                self.entry_year.set_text(self.default_year)
            finally:
                self._setting_year_programmatically = False
            self.update_cover_preview(None)
            self._autosave_session_restored = False
        analysis_settings = {
            "source_mode": source_mode,
            "source_url": source_url,
            "browser_cookies": (
                self.combo_cookies.get_active_text()
                or BROWSER_COOKIE_CHOICES[0]
            ),
            "source_file": source_file,
            "source_identity": source_identity,
            "source_changed": source_changed,
            "analysis_mode": self.mode_stack.get_visible_child_name(),
            "silence_threshold": self.spin_thresh.get_value(),
            "silence_duration": self.spin_dur.get_value(),
            "minimum_track_duration": self.spin_min_track.get_value(),
        }
        self.set_buttons_sensitive(False)
        threading.Thread(
            target=self.run_analysis,
            args=(analysis_settings,),
            daemon=True,
        ).start()

    def run_analysis(self, analysis_settings):
        try:
            ffm, ffp = self.ensure_ffmpeg()
            is_url = analysis_settings["source_mode"] == "url"
            video_info = None
            if is_url:
                tf = self.download_from_url(
                    self.get_ytdlp_executable(),
                    ffm,
                    analysis_settings["source_url"],
                    browser_cookies=analysis_settings["browser_cookies"],
                )
                video_info = self.cached_video_info
            else:
                tf = analysis_settings["source_file"]
            if analysis_settings["source_changed"] or self.current_target_file != tf:
                self.current_project_path = None
                self.auto_fill_metadata(tf, video_info)
            self.current_target_file = tf
            preparation_status = (
                "Extraction audio terminée, préparation de l'analyse..."
                if is_url
                else "Préparation de l'analyse..."
            )
            self.set_progress(
                pulse=True, status=preparation_status
            )
            tdur = self.get_duration(ffp, tf)
            self.total_duration = tdur
            segs = []
            if analysis_settings["analysis_mode"] == "chapters":
                self.set_progress(
                    pulse=True,
                    status="Détection des silences et chapitres...",
                )
                chapter_process = subprocess.Popen(
                    [
                        ffp,
                        "-v",
                        "quiet",
                        "-print_format",
                        "json",
                        "-show_chapters",
                        tf,
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    start_new_session=(platform.system() != "Windows"),
                )
                self.active_process = chapter_process
                try:
                    chapter_stdout, chapter_stderr = chapter_process.communicate()
                finally:
                    self.active_process = None
                if self.cancel_requested:
                    raise InterruptedError("Analyse annulée par l'utilisateur.")
                if chapter_process.returncode != 0:
                    detail = chapter_stderr.strip()
                    raise RuntimeError(
                        "Échec de la lecture des chapitres."
                        f"{f' {detail}' if detail else ''}"
                    )
                for i, ch in enumerate(json.loads(chapter_stdout).get("chapters", []), 1):
                    segs.append((float(ch["start_time"]), float(ch["end_time"]), f"{i:02d} - {ch.get('tags', {}).get('title', f'Piste {i:02d}')}", True))
                if not segs and tdur > 0:
                    segs.append((0.0, tdur, "Piste 01", True))
            else:
                th = int(analysis_settings["silence_threshold"])
                du = analysis_settings["silence_duration"]
                mt = float(analysis_settings["minimum_track_duration"])
                self.set_progress(
                    pulse=True,
                    status="Détection des silences et chapitres...",
                )
                p_sil = subprocess.Popen(
                    [ffm, "-i", tf, "-af", f"silencedetect=noise={th}dB:d={du}", "-f", "null", "-"],
                    stderr=subprocess.PIPE,
                    text=True,
                    start_new_session=(platform.system() != "Windows"),
                )
                self.active_process = p_sil
                _, stderr_out = p_sil.communicate()
                self.active_process = None
                if self.cancel_requested:
                    raise InterruptedError("Analyse annulée par l'utilisateur.")
                if p_sil.returncode != 0:
                    detail = stderr_out.strip()
                    raise RuntimeError(f"Échec de la détection des silences.{f' {detail}' if detail else ''}")
                class _Res: pass
                res = _Res()
                res.stderr = stderr_out
                starts = [float(x) for x in re.findall(r"silence_start: ([0-9.]+)", res.stderr)]
                ends = [float(x) for x in re.findall(r"silence_end: ([0-9.]+)", res.stderr)]
                cuts = [0.0]
                for s, e in zip(starts, ends):
                    if (s + e) / 2.0 - cuts[-1] >= mt:
                        cuts.append((s + e) / 2.0)
                if len(cuts) > 1 and (tdur - cuts[-1]) < mt:
                    cuts.pop()
                cuts.append(tdur)
                for i in range(len(cuts) - 1):
                    segs.append((cuts[i], cuts[i+1], f"Piste {i+1:02d}", True))
            self.set_progress(pulse=True, status="Génération de l'onde sonore...")
            self.waveform_peaks = self.compute_waveform(ffm, tf, num_bins=12000)
            GLib.idle_add(self.refresh_waveform_image)
            self.detected_segments = segs
            GLib.idle_add(self._populate_tree, segs, tdur)
            if analysis_settings["source_identity"] is not None:
                self._last_analyzed_source = analysis_settings["source_identity"]
            final_status = (
                "Prêt (onde sonore indisponible)"
                if tdur > 0 and not self.waveform_peaks
                else f"Prêt : {len(segs)} pistes détectées."
            )
            self.set_progress(1.0, final_status, False)
        except InterruptedError:
            self.set_progress(0.0, "Analyse interrompue.", False)
            GLib.idle_add(self.refresh_waveform_image)
        except VideoDownloadError as e:
            self.set_progress(0.0, "Erreur de téléchargement", False)
            self.show_video_download_error(str(e))
        except Exception as e:
            self.set_progress(0.0, "Erreur d'analyse", False)
            self.show_error(str(e))
        finally:
            self.set_buttons_sensitive(True)

    def on_extract_clicked(self, widget):
        self.stop_audio_preview()
        extraction_settings = {
            "segments": list(self.detected_segments),
            "source_file": self.current_target_file,
            "cover_path": self.current_cover_path,
            "cover_crop_state": (
                self.cover_crop_offset,
                self.cover_crop_offset_y,
                self.cover_zoom,
            ),
            "format": self.combo_fmt.get_active_text(),
            "artist": self.entry_artist.get_text().strip(),
            "album": self.entry_album.get_text().strip(),
            "year": self.entry_year.get_text().strip(),
            "output_dir": self.entry_out.get_text(),
            "fade": self.chk_fade.get_active(),
            "normalize": self.chk_norm.get_active(),
            "trim_silence": self.chk_trim_silence.get_active(),
            "mastering_preset": self.combo_mastering.get_active_text(),
        }
        self.set_buttons_sensitive(False)
        threading.Thread(
            target=self.run_extraction,
            args=(extraction_settings,),
            daemon=True,
        ).start()

    def run_extraction(self, extraction_settings):
        try:
            export_segments = [
                segment
                for segment in extraction_settings["segments"]
                if segment[3]
            ]
            if not export_segments:
                raise ValueError("Aucune piste n'est cochée pour l'export.")
            ffm, _ = self.ensure_ffmpeg()
            fmt = extraction_settings["format"]
            if fmt not in EXPORT_FORMATS:
                raise ValueError(f"Format d'export invalide : {fmt!r}.")
            mastering_preset = extraction_settings.get(
                "mastering_preset", MASTERING_PRESETS[0]
            )
            if mastering_preset not in MASTERING_PRESET_FILTERS:
                raise ValueError(
                    f"Préréglage de mastering non pris en charge : {mastering_preset!r}."
                )
            copy_mode = fmt == DIRECT_COPY_FORMAT
            source_file = extraction_settings["source_file"]
            cover_path = extraction_settings["cover_path"]
            output_ext = os.path.splitext(source_file)[1].lstrip(".").lower() if copy_mode else fmt
            if not output_ext:
                raise ValueError(
                    "Impossible de déterminer l'extension du fichier audio source pour la copie directe."
                )
            artist = extraction_settings["artist"]
            album = extraction_settings["album"]
            year = extraction_settings["year"]
            if not album:
                album = os.path.splitext(os.path.basename(source_file))[0]
            out_dir = os.path.join(
                extraction_settings["output_dir"],
                self.sanitize_filename(f"{artist} - {album}" if artist else album),
            )
            os.makedirs(out_dir, exist_ok=True)
            cov = None
            if (
                cover_path
                and os.path.isfile(cover_path)
                and output_ext in COVER_COMPATIBLE_FORMATS
            ):
                cov = os.path.join(out_dir, "cover.jpg")
                fd, tmp_cov = tempfile.mkstemp(prefix=".concert_splitter_cover-", suffix=".jpg", dir=out_dir)
                os.close(fd)
                try:
                    cover_pixbuf = GdkPixbuf.Pixbuf.new_from_file(cover_path)
                    crop_x, crop_y, crop_side, _ = (
                        self._compute_cover_crop_rect(
                            cover_pixbuf,
                            extraction_settings.get(
                                "cover_crop_state",
                                (0.0, 0.0, 1.0),
                            ),
                        )
                    )
                    cover_filter = (
                        f"crop={crop_side}:{crop_side}:{crop_x}:{crop_y},"
                        "scale=800:800:flags=lanczos,unsharp=3:3:0.35"
                    )
                    subprocess.run(
                        [
                            ffm,
                            "-y",
                            "-v",
                            "error",
                            "-i",
                            cover_path,
                            "-vf",
                            cover_filter,
                            tmp_cov,
                        ],
                        check=True,
                    )
                    os.replace(tmp_cov, cov)
                finally:
                    if os.path.exists(tmp_cov):
                        os.remove(tmp_cov)
            cargs = (
                ["-c:a", "copy"]
                if copy_mode
                else {
                    "mp3": ["-c:a", "libmp3lame", "-q:a", "2"],
                    "flac": ["-c:a", "flac"],
                    "m4a": ["-c:a", "aac", "-b:a", "256k"],
                    "opus": ["-c:a", "libopus", "-b:a", "192k"],
                }[fmt]
            )
            tot = len(export_segments)
            for i, (s, e, title, _) in enumerate(export_segments, 1):
                self.set_progress((i - 1) / tot, f"Extraction ({i}/{tot}) : {title}.{output_ext}", False)
                af = []
                if not copy_mode:
                    if extraction_settings.get("trim_silence", False):
                        af.append(
                            "silenceremove=start_periods=1:start_duration=0.1:"
                            "start_threshold=-55dB:detection=peak,areverse,"
                            "silenceremove=start_periods=1:start_duration=0.1:"
                            "start_threshold=-55dB:detection=peak,areverse"
                        )
                    mastering_filter = MASTERING_PRESET_FILTERS[mastering_preset]
                    if mastering_filter:
                        af.append(mastering_filter)
                    if extraction_settings["normalize"]:
                        af.append("loudnorm=I=-16:TP=-1.5:LRA=11")
                    if extraction_settings["fade"] and (e - s) > 2.0:
                        af.append(f"afade=t=in:st=0:d=0.5,afade=t=out:st={max(0.0, e - s - 0.5):.3f}:d=0.5")
                af_args = ["-af", ",".join(af)] if af else []
                clean_t = re.sub(r"^\d+\s*-\s*", "", title).strip()
                meta = ["-metadata", f"title={clean_t}", "-metadata", f"album={album}", "-metadata", f"track={i}/{tot}"]
                if artist:
                    meta.extend(["-metadata", f"artist={artist}", "-metadata", f"album_artist={artist}"])
                if year:
                    meta.extend(["-metadata", f"date={year}"])
                out_name = self.sanitize_filename(f"{i:02d} - {clean_t}")
                out_f = os.path.join(out_dir, f"{out_name}.{output_ext}")
                if cov:
                    cover_args = [
                        "-map", "0:a", "-map", "1:v", "-c:v", "mjpeg",
                        "-disposition:v", "attached_pic",
                    ]
                    if output_ext in ("mp3", "m4a", "flac"):
                        cover_args.extend(["-id3v2_version", "3"])
                    cmd = [ffm, "-y", "-v", "error", "-ss", str(s), "-to", str(e), "-i", source_file, "-i", cov, *cover_args, *af_args, *meta, *cargs, out_f]
                else:
                    cmd = [ffm, "-y", "-v", "error", "-ss", str(s), "-to", str(e), "-i", source_file, "-vn", *af_args, *meta, *cargs, out_f]
                fd, tmp_out = tempfile.mkstemp(prefix=".concert_splitter-", suffix=f".{output_ext}", dir=out_dir)
                os.close(fd)
                cmd[-1] = tmp_out
                try:
                    subprocess.run(cmd, check=True)
                    os.replace(tmp_out, out_f)
                finally:
                    if os.path.exists(tmp_out):
                        os.remove(tmp_out)
            self.last_output_folder = out_dir
            self._extraction_succeeded = True
            self._clear_autosave_file()
            self.set_progress(1.0, f"Terminé ! {tot} pistes extraites.", False)
            GLib.idle_add(self._dlg, Gtk.MessageType.INFO, "Extraction terminée", f"{tot} pistes enregistrées dans :\n{out_dir}")
        except Exception as e:
            self.set_progress(0.0, "Erreur", False)
            self.show_error(str(e))
        finally:
            self.set_buttons_sensitive(True)

if __name__ == "__main__":
    win = ConcertSplitterWindow()
    win.connect("destroy", win.on_window_destroy)
    win.show_all()
    GLib.timeout_add(600, win._restore_autosave_if_available)
    Gtk.main()
