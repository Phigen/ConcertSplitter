import array
import base64
import binascii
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
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from html.parser import HTMLParser
from PySide6.QtCore import QStandardPaths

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

EMBEDDED_MANIFEST_RE = re.compile(
    r"""(?P<url>(?:(?:https?:)?//[^\s"'<>\\]*|(?:\.\.?/|/)?[A-Za-z0-9_~%.-][A-Za-z0-9_~%./+-]*)\.(?:m3u8|mpd)(?:\?[^\s"'<>\\]*)?)""",
    re.IGNORECASE,
)


class VideoDownloadError(RuntimeError):
    pass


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
        return self.og_title or " ".join("".join(self._title_parts).split()) or None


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
        node = {"tag": tag.lower(), "attrs": dict(attrs), "children": []}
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


def get_resource_path(relative_path: str) -> str:
    """Retourne le chemin absolu d'une ressource (compatible PyInstaller)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        base = sys._MEIPASS
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    candidate = os.path.join(base, relative_path)
    if os.path.isfile(candidate):
        return candidate
    appdir = os.environ.get("APPDIR", "")
    if appdir:
        candidate_appdir = os.path.join(appdir, relative_path)
        if os.path.isfile(candidate_appdir):
            return candidate_appdir
    return relative_path


def get_app_data_dir() -> str:
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    if not base:
        base = os.path.join(os.path.expanduser("~"), ".local", "share")
    path = os.path.join(base, "ConcertSplitter")
    os.makedirs(path, exist_ok=True)
    return path


def get_app_cache_dir() -> str:
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
    if not base:
        base = os.path.join(os.path.expanduser("~"), ".cache")
    path = os.path.join(base, "ConcertSplitter")
    os.makedirs(path, exist_ok=True)
    return path


def get_default_music_dir() -> str:
    music = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MusicLocation)
    if not music:
        music = os.path.join(os.path.expanduser("~"), "Music")
    return os.path.join(music, "Concerts")


def popen_kwargs() -> dict:
    """Options subprocess adaptées à Windows (sans console flash) et Unix."""
    if platform.system() == "Windows":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        return {
            "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW,
            "startupinfo": startupinfo,
        }
    return {"start_new_session": True}


def terminate_process_group(proc) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        if platform.system() == "Windows":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except (OSError, ProcessLookupError):
        try:
            proc.terminate()
        except OSError:
            return
    try:
        proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        try:
            if platform.system() != "Windows":
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            else:
                proc.kill()
        except (OSError, ProcessLookupError):
            try:
                proc.kill()
            except OSError:
                pass


def open_folder_native(folder_path: str) -> None:
    if not os.path.isdir(folder_path):
        return
    sys_name = platform.system()
    if sys_name == "Windows":
        os.startfile(os.path.normpath(folder_path))
    elif sys_name == "Darwin":
        subprocess.Popen(["open", folder_path])
    else:
        subprocess.Popen(["xdg-open", folder_path])


class ConcertEngine:
    """Moteur métier indépendant de l'interface graphique."""

    def __init__(self, temp_dir: str):
        self.temp_dir = temp_dir
        self.app_data_dir = get_app_data_dir()
        ext = ".exe" if platform.system() == "Windows" else ""
        self.local_ytdlp = os.path.join(self.app_data_dir, f"yt-dlp{ext}")
        self.local_ffmpeg = os.path.join(self.app_data_dir, f"ffmpeg{ext}")
        self.local_ffprobe = os.path.join(self.app_data_dir, f"ffprobe{ext}")
        self.local_ffplay = os.path.join(self.app_data_dir, f"ffplay{ext}")
        self.local_deno = os.path.join(self.app_data_dir, f"deno{ext}")

        self.active_process = None
        self.cancel_requested = False
        self.cached_url = None
        self.cached_downloaded_file = None
        self.cached_video_info = None

    @staticmethod
    def format_time(sec: float) -> str:
        sec = int(round(sec))
        h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
        return f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"

    @staticmethod
    def parse_time(time_str: str) -> int:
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

    @staticmethod
    def sanitize_filename(name: str) -> str:
        return re.sub(r'[\\/*?:"<>|]', "_", name).strip()

    @staticmethod
    def make_executable(fp: str) -> None:
        if platform.system() != "Windows" and os.path.exists(fp):
            os.chmod(fp, os.stat(fp).st_mode | stat.S_IEXEC)

    def get_deno_path(self):
        if os.path.isfile(self.local_deno):
            if platform.system() == "Windows" or os.access(self.local_deno, os.X_OK):
                return self.local_deno
        return shutil.which("deno")

    def ensure_deno(self, progress_cb=None) -> str:
        deno_path = self.get_deno_path()
        sys_name = platform.system()
        machine = platform.machine().lower()

        asset_name = None
        if sys_name == "Windows" and machine in ("amd64", "x86_64"):
            asset_name = "deno-x86_64-pc-windows-msvc.zip"
        elif sys_name == "Darwin":
            if "arm" in machine or "aarch64" in machine:
                asset_name = "deno-aarch64-apple-darwin.zip"
            else:
                asset_name = "deno-x86_64-apple-darwin.zip"
        elif sys_name == "Linux" and machine in ("x86_64", "amd64"):
            asset_name = "deno-x86_64-unknown-linux-gnu.zip"

        if asset_name is None:
            return "Deno disponible" if deno_path else "Deno non requis sur cette architecture"

        if progress_cb:
            progress_cb(None, "Vérification de Deno...", True)

        request = urllib.request.Request(
            "https://api.github.com/repos/denoland/deno/releases/latest",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "ConcertSplitter"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            release = json.load(response)
        latest_tag = release.get("tag_name") if isinstance(release, dict) else None
        latest_match = re.search(r"\d+(?:\.\d+){1,2}", latest_tag) if isinstance(latest_tag, str) else None
        if latest_match is None:
            raise RuntimeError("La dernière version de Deno est introuvable.")
        latest_version = tuple(int(part) for part in latest_match.group().split("."))

        if deno_path:
            try:
                result = subprocess.run(
                    [deno_path, "--version"],
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=10,
                    **popen_kwargs(),
                )
                current_match = re.search(r"(?m)^deno\s+(\d+(?:\.\d+){1,2})\b", result.stdout)
                if current_match:
                    current_version = tuple(int(part) for part in current_match.group(1).split("."))
                    if current_version >= latest_version:
                        return f"Deno déjà à jour ({current_match.group(1)})"
            except (OSError, subprocess.SubprocessError):
                logging.info("Deno existant inutilisable ; téléchargement d'une version à jour.")

        download_url = (
            f"https://github.com/denoland/deno/releases/download/"
            f"{latest_tag}/{asset_name}"
        )
        if progress_cb:
            progress_cb(None, f"Téléchargement de Deno {latest_tag}...", True)

        bin_name = "deno.exe" if sys_name == "Windows" else "deno"
        with tempfile.TemporaryDirectory(dir=self.app_data_dir, prefix=".deno-") as tmp_dir:
            archive_path = os.path.join(tmp_dir, asset_name)
            deno_temp_path = os.path.join(tmp_dir, bin_name)
            urllib.request.urlretrieve(download_url, archive_path)
            try:
                with zipfile.ZipFile(archive_path) as archive:
                    with archive.open(bin_name) as source, open(deno_temp_path, "wb") as destination:
                        shutil.copyfileobj(source, destination)
            except (KeyError, zipfile.BadZipFile) as error:
                raise RuntimeError("L'archive officielle de Deno est invalide.") from error
            self.make_executable(deno_temp_path)
            os.replace(deno_temp_path, self.local_deno)

        version_text = ".".join(str(part) for part in latest_version)
        return f"Deno mis à jour ({version_text})"

    def ensure_ffmpeg(self, progress_cb=None):
        if os.path.isfile(self.local_ffmpeg) and os.path.isfile(self.local_ffprobe):
            return self.local_ffmpeg, self.local_ffprobe
        if shutil.which("ffmpeg") and shutil.which("ffprobe"):
            return shutil.which("ffmpeg"), shutil.which("ffprobe")

        if progress_cb:
            progress_cb(None, "Téléchargement initial de FFmpeg...", True)

        sys_name = platform.system()
        machine = platform.machine().lower()

        if sys_name == "Windows":
            arc = "ffmpeg-master-latest-win64-gpl.zip"
            url = (
                "https://github.com/BtbN/FFmpeg-Builds/releases/download/"
                f"latest/{arc}"
            )
            tmp = os.path.join(self.app_data_dir, arc)
            urllib.request.urlretrieve(url, tmp)
            targets = {
                "ffmpeg.exe": self.local_ffmpeg,
                "ffprobe.exe": self.local_ffprobe,
                "ffplay.exe": self.local_ffplay,
            }
            with zipfile.ZipFile(tmp, "r") as zf:
                for member in zf.infolist():
                    b = os.path.basename(member.filename)
                    if b in targets and not member.is_dir():
                        with zf.open(member) as src, open(targets[b], "wb") as dst:
                            shutil.copyfileobj(src, dst)
            os.remove(tmp)
            return self.local_ffmpeg, self.local_ffprobe

        if sys_name == "Darwin":
            for prefix in ("/opt/homebrew/bin", "/opt/local/bin", "/usr/local/bin"):
                f_bin, p_bin = os.path.join(prefix, "ffmpeg"), os.path.join(prefix, "ffprobe")
                if os.path.isfile(f_bin) and os.path.isfile(p_bin):
                    return f_bin, p_bin

            # Téléchargement des binaires statiques macOS (evermeet.cx)
            for tool, target_path in (
                ("ffmpeg", self.local_ffmpeg),
                ("ffprobe", self.local_ffprobe),
            ):
                if progress_cb:
                    progress_cb(None, f"Téléchargement de {tool} pour macOS...", True)
                zip_url = f"https://evermeet.cx/{tool}/getrelease/zip"
                tmp_zip = os.path.join(self.app_data_dir, f"{tool}.zip")
                urllib.request.urlretrieve(zip_url, tmp_zip)
                with zipfile.ZipFile(tmp_zip, "r") as zf:
                    for member in zf.infolist():
                        if os.path.basename(member.filename) == tool and not member.is_dir():
                            with zf.open(member) as src, open(target_path, "wb") as dst:
                                shutil.copyfileobj(src, dst)
                            self.make_executable(target_path)
                os.remove(tmp_zip)
            return self.local_ffmpeg, self.local_ffprobe

        # Linux
        arch = "linuxarm64" if ("arm" in machine or "aarch64" in machine) else "linux64"
        arc = f"ffmpeg-master-latest-{arch}-gpl.tar.xz"
        url = (
            "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
            f"{arc}"
        )
        tmp = os.path.join(self.app_data_dir, arc)
        urllib.request.urlretrieve(url, tmp)
        targets = {
            "ffmpeg": self.local_ffmpeg,
            "ffprobe": self.local_ffprobe,
            "ffplay": self.local_ffplay,
        }
        with tarfile.open(tmp, "r:xz") as tar:
            for m in tar.getmembers():
                b = os.path.basename(m.name)
                if b in targets and m.isfile():
                    with tar.extractfile(m) as src, open(targets[b], "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    self.make_executable(targets[b])
        os.remove(tmp)
        return self.local_ffmpeg, self.local_ffprobe

    def get_ffplay_executable(self, ffmpeg_bin: str):
        if os.path.isfile(self.local_ffplay):
            return self.local_ffplay
        ffmpeg_path = shutil.which(ffmpeg_bin) or ffmpeg_bin
        ffplay_name = "ffplay.exe" if platform.system() == "Windows" else "ffplay"
        sibling = os.path.join(os.path.dirname(os.path.abspath(ffmpeg_path)), ffplay_name)
        if os.path.isfile(sibling):
            return sibling
        return shutil.which("ffplay")

    def get_ytdlp_executable(self, force: bool = False, progress_cb=None) -> str:
        if not force:
            if os.path.isfile(self.local_ytdlp):
                return self.local_ytdlp
            if shutil.which("yt-dlp"):
                return shutil.which("yt-dlp")

        sys_name = platform.system()
        machine = platform.machine().lower()
        if sys_name == "Windows":
            bname = "yt-dlp.exe"
        elif sys_name == "Darwin":
            bname = "yt-dlp_macos"
        else:
            bname = "yt-dlp_linux_aarch64" if "aarch64" in machine else "yt-dlp_linux"

        url = (
            "https://github.com/yt-dlp/yt-dlp/releases/latest/download/"
            f"{bname}"
        )
        if progress_cb:
            progress_cb(None, f"Téléchargement de {bname}...", True)
        urllib.request.urlretrieve(url, self.local_ytdlp)
        self.make_executable(self.local_ytdlp)
        return self.local_ytdlp

    def get_duration(self, ffprobe_bin: str, fp: str) -> float:
        res = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                fp,
            ],
            capture_output=True,
            text=True,
            **popen_kwargs(),
        )
        try:
            duration = float(res.stdout.strip())
        except (AttributeError, TypeError, ValueError) as error:
            raise RuntimeError("Impossible de lire la durée du fichier multimédia.") from error
        if not math.isfinite(duration):
            raise RuntimeError("Impossible de lire la durée du fichier multimédia.")
        return duration

    def compute_waveform(self, ffmpeg_bin: str, filepath: str, num_bins: int = 12000) -> list:
        try:
            cmd = [
                ffmpeg_bin,
                "-v",
                "error",
                "-vn",
                "-sn",
                "-dn",
                "-i",
                filepath,
                "-ac",
                "1",
                "-ar",
                "8000",
                "-f",
                "s16le",
                "-",
            ]
            p_wave = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                **popen_kwargs(),
            )
            self.active_process = p_wave
            stdout_data, _ = p_wave.communicate()
            self.active_process = None
            if self.cancel_requested:
                raise InterruptedError("Analyse annulée par l'utilisateur.")
            samples = array.array("h")
            samples.frombytes(stdout_data[: len(stdout_data) - (len(stdout_data) % 2)])
            if not samples:
                return []
            step = max(1, (len(samples) + num_bins - 1) // num_bins)
            peaks = []
            for start in range(0, len(samples), step):
                end = min(len(samples), start + step)
                peak = 0
                for index in range(start, end):
                    val = abs(samples[index])
                    if val > peak:
                        peak = val
                peaks.append(peak / 32768.0)
            max_p = max(peaks) if peaks else 1.0
            if max_p > 0:
                peaks = [min(1.0, peak / max_p) for peak in peaks]
            return peaks[:num_bins]
        except InterruptedError:
            raise
        except Exception:
            logging.warning("Impossible de générer l'onde sonore pour %s.", filepath, exc_info=True)
            return []

    def detect_chapters(self, ffprobe_bin: str, filepath: str, total_dur: float) -> list:
        chapter_process = subprocess.Popen(
            [ffprobe_bin, "-v", "quiet", "-print_format", "json", "-show_chapters", filepath],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            **popen_kwargs(),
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
            raise RuntimeError(f"Échec de la lecture des chapitres.{f' {detail}' if detail else ''}")
        segs = []
        for i, ch in enumerate(json.loads(chapter_stdout).get("chapters", []), 1):
            chapter_title = self.fix_mojibake(
                str(ch.get("tags", {}).get("title", f"Piste {i:02d}"))
            )
            segs.append(
                (
                    float(ch["start_time"]),
                    float(ch["end_time"]),
                    f"{i:02d} - {chapter_title}",
                    True,
                )
            )
        if not segs and total_dur > 0:
            segs.append((0.0, total_dur, "Piste 01", True))
        return segs

    @staticmethod
    def fix_mojibake(text: str) -> str:
        for encoding in ("cp1252", "latin1"):
            try:
                decoded = text.encode(encoding).decode("utf-8")
            except UnicodeError:
                continue
            if decoded != text:
                text = decoded
                break
        return html.unescape(text)

    def detect_silences(
        self, ffmpeg_bin: str, filepath: str, total_dur: float, threshold_db: int, silence_dur: float, min_track_dur: float
    ) -> list:
        p_sil = subprocess.Popen(
            [ffmpeg_bin, "-i", filepath, "-af", f"silencedetect=noise={threshold_db}dB:d={silence_dur}", "-f", "null", "-"],
            stderr=subprocess.PIPE,
            text=True,
            **popen_kwargs(),
        )
        self.active_process = p_sil
        _, stderr_out = p_sil.communicate()
        self.active_process = None
        if self.cancel_requested:
            raise InterruptedError("Analyse annulée par l'utilisateur.")
        if p_sil.returncode != 0:
            detail = stderr_out.strip()
            raise RuntimeError(f"Échec de la détection des silences.{f' {detail}' if detail else ''}")

        starts = [float(x) for x in re.findall(r"silence_start: ([0-9.]+)", stderr_out)]
        ends = [float(x) for x in re.findall(r"silence_end: ([0-9.]+)", stderr_out)]
        cuts = [0.0]
        for s, e in zip(starts, ends):
            if (s + e) / 2.0 - cuts[-1] >= min_track_dur:
                cuts.append((s + e) / 2.0)
        if len(cuts) > 1 and (total_dur - cuts[-1]) < min_track_dur:
            cuts.pop()
        cuts.append(total_dur)
        return [(cuts[i], cuts[i + 1], f"Piste {i + 1:02d}", True) for i in range(len(cuts) - 1)]

    def _find_embedded_streams(self, page_url: str):
        request = urllib.request.Request(
            page_url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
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
            page_html.replace("\\/", "/").replace("\\u002F", "/").replace("\\u002f", "/")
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

    @staticmethod
    def _should_find_embedded_stream(url: str, returncode: int, output: str, media_files: list) -> bool:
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

    @staticmethod
    def _raise_browser_cookie_error(output: str, browser_cookies: str) -> None:
        if browser_cookies == BROWSER_COOKIE_CHOICES[0]:
            return
        normalized_output = output.lower()
        browser_name = browser_cookies.partition(":")[2].strip().lower()
        cookie_or_browser_error = "cookie" in normalized_output or browser_name in normalized_output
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

    def download_from_url(
        self,
        ytdlp_bin: str,
        ffmpeg_bin: str,
        url: str,
        restoring_project: bool = False,
        browser_cookies: str = BROWSER_COOKIE_CHOICES[0],
        progress_cb=None,
    ):
        """Télécharge l'audio et retourne (audio_path, thumb_path, video_info)."""
        if self.cached_url == url and self.cached_downloaded_file and os.path.isfile(self.cached_downloaded_file):
            return self.cached_downloaded_file, None, self.cached_video_info

        video_info = None
        deno_path = self.get_deno_path()
        browser_name = browser_cookies.partition(":")[2].strip().lower()
        for f in os.listdir(self.temp_dir):
            fp = os.path.join(self.temp_dir, f)
            if os.path.isfile(fp):
                os.remove(fp)

        if progress_cb:
            progress_cb(0.0, "Connexion à la plateforme...", True)
        total_video_duration = 0.0

        def duration_from_info(info):
            duration = (info.get("duration") or 0) if isinstance(info, dict) else 0
            try:
                duration = float(duration)
            except (TypeError, ValueError, OverflowError):
                return 0.0
            return duration if math.isfinite(duration) and duration > 0 else 0.0

        def extract_video_info(target_url, referer=None):
            if progress_cb:
                progress_cb(None, "Récupération des informations vidéo...", True)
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
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                **popen_kwargs(),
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
                self._raise_browser_cookie_error("\n".join(output_lines), browser_cookies)
            return found_info

        def run_ytdlp(target_url, referer=None):
            command = [
                ytdlp_bin,
                "--ffmpeg-location",
                os.path.dirname(os.path.abspath(ffmpeg_bin)),
                "-f",
                "bestaudio/best",
            ]
            if deno_path:
                command.extend(["--js-runtimes", f"deno:{deno_path}"])
            if browser_name:
                command.extend(["--cookies-from-browser", browser_name])
            if restoring_project:
                command.append("--no-write-thumbnail")
            else:
                command.extend(["--embed-chapters", "--write-thumbnail", "--convert-thumbnails", "jpg"])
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
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env={**os.environ, "PYTHONUNBUFFERED": "1"},
                **popen_kwargs(),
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
                        pass
                    else:
                        if isinstance(parsed_info, dict):
                            found_video_info = parsed_info

                progress = re.search(r"(\d+(?:\.\d+)?)%", record)
                if "[download]" in record and progress:
                    pct = float(progress.group(1))
                    if progress_cb:
                        progress_cb(pct / 100.0, record.replace("[download]", "Téléchargement :").strip(), False)
                    return

                ffmpeg_time = re.search(r"\btime=(\d+):(\d{2}):(\d{2}(?:\.\d+)?)", record)
                if ffmpeg_time:
                    hours, minutes, seconds = ffmpeg_time.groups()
                    elapsed_seconds = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
                    elapsed_label = f"{int(elapsed_seconds) // 60:02d}:{int(elapsed_seconds) % 60:02d}"
                    if total_video_duration > 0:
                        fraction = min(0.99, max(0.0, elapsed_seconds / total_video_duration))
                        total_label = f"{int(total_video_duration) // 60:02d}:{int(total_video_duration) % 60:02d}"
                        if progress_cb:
                            progress_cb(
                                fraction,
                                f"Téléchargement du flux : {round(fraction * 100)} % ({elapsed_label} / {total_label})",
                                False,
                            )
                    else:
                        if progress_cb:
                            progress_cb(None, f"Téléchargement du flux : {elapsed_label} récupérés...", True)
                    return

                fragment = re.search(r"\bfrag(?:ments?)?\s*(?::\s*)?(\d+)\s*(?:/|of)\s*(\d+)", record, re.IGNORECASE)
                if fragment and int(fragment.group(2)) > 0:
                    completed = int(fragment.group(1))
                    total = int(fragment.group(2))
                    fraction = min(1.0, completed / total)
                    if progress_cb:
                        progress_cb(fraction, f"Téléchargement : {round(fraction * 100)} % (fragment {completed}/{total})", False)

            for line in process.stdout:
                for record in line.replace("\r", "\n").splitlines():
                    process_record(record)
            process.wait()
            self.active_process = None
            if self.cancel_requested:
                raise InterruptedError("Analyse annulée par l'utilisateur.")
            if process.returncode != 0:
                self._raise_browser_cookie_error("\n".join(output_lines), browser_cookies)
                raise VideoDownloadError(
                    f"Échec du téléchargement par yt-dlp.\n\nDétail : {''.join(output_lines).strip()}"
                )
            return process.returncode, found_video_info, "\n".join(output_lines)

        def downloaded_media_files():
            return [
                os.path.join(self.temp_dir, name)
                for name in os.listdir(self.temp_dir)
                if os.path.isfile(os.path.join(self.temp_dir, name))
                and not name.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
            ]

        video_info = extract_video_info(url)
        total_video_duration = duration_from_info(video_info)
        if progress_cb:
            progress_cb(None, "Téléchargement et extraction audio...", True)
        returncode, downloaded_info, output = run_ytdlp(url)
        if downloaded_info:
            video_info = downloaded_info
            if total_video_duration <= 0:
                total_video_duration = duration_from_info(downloaded_info)

        media_files = downloaded_media_files()
        if self._should_find_embedded_stream(url, returncode, output, media_files):
            if progress_cb:
                progress_cb(None, "Recherche d'un flux vidéo intégré dans la page...", True)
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
                if progress_cb:
                    progress_cb(None, "Téléchargement du flux vidéo intégré...", True)
                returncode, stream_video_info, output = run_ytdlp(stream_url, referer=url)
                media_files = downloaded_media_files()
                if returncode == 0 and media_files:
                    video_info = stream_video_info or stream_info or video_info
                    if total_video_duration <= 0:
                        total_video_duration = duration_from_info(video_info)
                    break
                last_stream_error = output.strip()
            else:
                detail = f"\n\nDétail : {last_stream_error}" if last_stream_error else ""
                raise VideoDownloadError(f"Échec du téléchargement du flux vidéo intégré.\nVérifiez le lien.{detail}")

            if not isinstance(video_info, dict):
                video_info = {}
            if page_title and not (isinstance(video_info.get("title"), str) and video_info["title"].strip()):
                video_info["title"] = page_title
        elif returncode != 0:
            raise VideoDownloadError(f"Échec du téléchargement.\nVérifiez le lien.\n\nDétail : {output.strip()}")
        elif not media_files:
            raise RuntimeError("yt-dlp n'a téléchargé aucun fichier vidéo exploitable.")

        audio_f, thumb_f = None, None
        for f in os.listdir(self.temp_dir):
            fp = os.path.join(self.temp_dir, f)
            if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                thumb_f = fp
            else:
                audio_f = fp

        self.cached_url, self.cached_downloaded_file = url, audio_f
        self.cached_video_info = video_info
        return audio_f, thumb_f, video_info

    # --- PARSING METADATA, TRACKLISTS & SETLIST.FM ---
    @staticmethod
    def parse_auto_metadata(filename: str, video_info=None):
        info = video_info if isinstance(video_info, dict) else {}
        raw_title = info.get("title")
        if not isinstance(raw_title, str) or not raw_title.strip():
            raw_title = os.path.splitext(os.path.basename(filename))[0]
        clean = ConcertEngine.fix_mojibake(raw_title.strip())
        noise_tokens = (
            r"(?:full\s+concert|arte\s+concert|concert\s+arte|"
            r"hd(?:\s*\d{3,4}p)?|4k(?:\s+uhd)?|uhd|"
            r"official(?:\s+(?:video|audio|music\s+video))?|live)"
        )
        clean = re.sub(
            re.compile(rf"\s*(?:\(\s*{noise_tokens}\s*\)|\[\s*{noise_tokens}\s*\])", re.IGNORECASE),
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
            ym = re.match(r"^(\d{4})", str(year_value).strip())
            if ym and ym.group(1) != "0000":
                video_year = ym.group(1)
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

        return artist, album, video_year or title_year

    @staticmethod
    def clean_setlist_ui_line(line: str) -> str:
        line = re.sub(r"\s*(?:[-–—|:]\s*)?play video\s*$", "", line, flags=re.IGNORECASE)
        if line.strip().casefold() in {
            "play video", "play", "view more set times", "share setlist", "edit setlist", "setlist"
        }:
            return ""
        return line

    @classmethod
    def clean_setlist_ui_text(cls, text: str) -> str:
        numbered_line = re.compile(r"^\s*\d{1,3}\s*[.)-]\s+")
        lines = []
        for line in text.splitlines():
            cleaned_line = cls.clean_setlist_ui_line(line).strip()
            if cleaned_line or not line.strip():
                lines.append(cleaned_line)

        if sum(bool(numbered_line.match(line)) for line in lines) >= 2:
            grouped_lines = []
            started_tracks = False
            for line in lines:
                if not line or re.match(r"^\s*note\s*:", line, re.IGNORECASE):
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
                if line and re.fullmatch(r"\([^()]+\)", line) and grouped_lines and grouped_lines[-1]:
                    grouped_lines[-1] = f"{grouped_lines[-1]} {line}".strip()
                else:
                    grouped_lines.append(line)
            lines = grouped_lines

        cleaned_text = "\n".join(lines)
        if text.endswith(("\n", "\r")) and lines:
            cleaned_text += "\n"
        return cleaned_text

    @classmethod
    def clean_tracklist_title(cls, line: str, timestamp_match=None) -> str:
        if timestamp_match:
            line = timestamp_match.group("title")
        line = cls.clean_setlist_ui_line(line)
        line = re.sub(r"^\s*(?:encore|tracklist|setlist|set\s+\d+)\s*:\s*", "", line, flags=re.IGNORECASE)
        line = re.sub(r"^\s*(?:#\s*\d{1,3}\s*|\d{1,3}\s*[.)-]\s*)", "", line)
        line = re.sub(r"\s*[\[(]\s*\d+:\d{2}(?::\d{2})?\s*[\])]\s*$", "", line)
        line = re.sub(r"\b\d+:\d{2}(?::\d{2})?\b", "", line)
        line = re.sub(r"\s*[\[(]\s*(?:official\s+video|hd|live)\s*[\])]", "", line, flags=re.IGNORECASE)
        line = re.sub(r"\bsong\s+played\s+from\s+tape\b", "", line, flags=re.IGNORECASE)
        title = re.sub(r"[\s\-–—|:]+$", "", line).strip(" \t-–—|:")
        return cls.clean_setlist_ui_line(title).strip(" \t-–—|:()[]")

    @staticmethod
    def parse_tracklist_timestamp(value: str):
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

    @staticmethod
    def fetch_setlist_fm_page(url: str) -> str:
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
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
    def _format_setlist_fm_date(value: str) -> str:
        value = " ".join(value.split())
        if not value:
            return ""
        try:
            parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.strftime("%d/%m/%Y")
        except ValueError:
            pass
        for date_format in (
            "%d/%m/%Y", "%d %b %Y", "%d %B %Y", "%a, %d %b %Y",
            "%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y",
        ):
            try:
                return datetime.datetime.strptime(value, date_format).strftime("%d/%m/%Y")
            except ValueError:
                continue
        return value

    @classmethod
    def parse_setlist_fm_search_results(cls, page_html: str) -> list:
        parser = _SetlistFmDocumentParser()
        parser.feed(page_html)
        results = []
        seen_urls = set()
        date_pattern = re.compile(
            r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]+\s+\d{4}\b|\b[A-Za-z]+\s+\d{1,2},?\s+\d{4}\b",
            re.IGNORECASE,
        )
        ignored_classes = {"comment", "songcomment", "songinfo", "setlistcomment", "setlistinfo"}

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
                or not (parsed_url.hostname.lower() == "setlist.fm" or parsed_url.hostname.lower().endswith(".setlist.fm"))
                or not parsed_url.path.startswith("/setlist/")
            ):
                continue
            setlist_url = urllib.parse.urlunsplit((parsed_url.scheme, parsed_url.netloc, parsed_url.path, "", ""))
            if setlist_url in seen_urls:
                continue

            anchor_text = " ".join(parser.node_text(node).split())
            row = node
            for ancestor in reversed(ancestors):
                classes = ancestor["attrs"].get("class", "").lower().split()
                if (
                    any("setlistpreview" in name for name in classes)
                    or ancestor["tag"] == "article"
                    or (ancestor["tag"] == "li" and len(parser.node_text(ancestor)) < 1000)
                ):
                    row = ancestor
                    break
            if row is node and ancestors:
                row = ancestors[-1]

            row_text = " ".join(parser.node_text(row, ignored_classes).split())
            descendants = [(child, parents) for child, parents in parser.iter_nodes(row)]
            venue, artist, raw_date, song_count = "", "", "", None
            for child, _ in descendants:
                attrs = child["attrs"]
                classes = attrs.get("class", "").lower().split()
                child_text = " ".join(parser.node_text(child, ignored_classes).split())
                child_url = urllib.parse.urlsplit(urllib.parse.urljoin("https://setlist.fm", attrs.get("href", "")))
                if child["tag"] == "a" and child_url.path.startswith(("/venue/", "/festival/")) and child_text and not venue:
                    venue = child_text
                if any(name in classes for name in ("artistname", "bandname")) and child_text and not artist:
                    artist = child_text
                if child["tag"] == "time" and not raw_date:
                    raw_date = attrs.get("datetime", "") or child_text
                if any("date" in name.lower() for name in classes) and child_text and not raw_date:
                    raw_date = attrs.get("datetime", "") or child_text
                if any("songcount" in name.lower() for name in classes):
                    count_match = re.search(r"\d+", child_text)
                    if count_match:
                        song_count = int(count_match.group())

            if song_count is None:
                song_count = (
                    sum(
                        1
                        for child, _ in descendants
                        if "songlabel" in {name.lower() for name in child["attrs"].get("class", "").split()}
                        and parser.node_text(child, ignored_classes).strip()
                    )
                    or None
                )

            if not raw_date:
                date_match = date_pattern.search(row_text)
                if date_match:
                    raw_date = date_match.group()
            date_label = cls._format_setlist_fm_date(raw_date)
            if not venue:
                venue_match = re.search(
                    r"\bat\s+(.+?)(?=,\s*(?:\d{1,2}\s+)?[A-Za-z]+\s+\d{4}\b|$)", anchor_text, re.IGNORECASE
                )
                if venue_match:
                    venue = venue_match.group(1).strip(" ,—-")
            if not artist:
                artist_match = re.split(r"\s+(?:setlist|set\s+list)\b", anchor_text, maxsplit=1, flags=re.IGNORECASE)
                artist = artist_match[0].strip() if artist_match else ""
            if song_count is None:
                count_match = re.search(r"\b(\d+)\s+(?:songs?|tracks?|titres)\b", row_text, re.IGNORECASE)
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

    @classmethod
    def parse_setlist_fm_songs(cls, page_html: str) -> list:
        parser = _SetlistFmDocumentParser()
        parser.feed(page_html)
        songs = []
        ignored_classes = {
            "comment", "songcomment", "songinfo", "setlistcomment", "setlistinfo",
            "playvideo", "play-video", "playvideobutton",
        }

        def append_song(raw_title):
            title = cls.clean_tracklist_title(" ".join(raw_title.split()))
            title = re.sub(
                r"\s*[\[(]\s*(?:taped|snippet|partial|technical comment)[^\])]*[\])]\s*$",
                "",
                title,
                flags=re.IGNORECASE,
            ).strip()
            if not title or re.fullmatch(r"encore(?:\s+\d+)?", title, re.IGNORECASE):
                return
            if re.match(r"^(?:taped|snippet|partial|technical comment|comment)\b", title, re.IGNORECASE):
                return
            songs.append(title)

        for node, ancestors in parser.iter_nodes():
            classes = set(node["attrs"].get("class", "").lower().split())
            if "songlabel" not in classes:
                continue
            if any("songlabel" in ancestor["attrs"].get("class", "").lower().split() for ancestor in ancestors):
                continue
            append_song(parser.node_text(node, ignored_classes))

        if not songs:
            list_item_classes = {
                "song", "songitem", "song-list-item", "setlistsong", "setlistsongitem", "setlistlistitem"
            }
            for node, _ in parser.iter_nodes():
                classes = {name.lower() for name in node["attrs"].get("class", "").split()}
                if node["tag"] in {"li", "div"} and (
                    classes.intersection(list_item_classes)
                    or any(name.startswith(("songitem", "setlistlistitem", "setlistsong")) for name in classes)
                ):
                    append_song(parser.node_text(node, ignored_classes))
        return songs

    # --- VALIDATION PROJET .CSPLIT.JSON ---
    @staticmethod
    def normalize_markers(markers: list, duration=None) -> list:
        normalized = []
        for marker in sorted(markers):
            marker = float(marker)
            if duration is not None and marker > duration:
                continue
            if not normalized or marker - normalized[-1] > 0.2:
                normalized.append(marker)
        return normalized

    @classmethod
    def validate_project(cls, project: dict, filepath: str) -> dict:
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

        browser_cookies = project.get("browser_cookies", BROWSER_COOKIE_CHOICES[0])
        if browser_cookies not in BROWSER_COOKIE_CHOICES:
            raise ValueError(f"Option de cookies du navigateur non prise en charge : {browser_cookies!r}.")

        output_dir = project.get("output_dir", get_default_music_dir())
        if not isinstance(output_dir, str):
            raise ValueError("Le dossier de sortie du projet doit être du texte.")

        metadata = project.get("metadata")
        if not isinstance(metadata, dict):
            raise ValueError("Les métadonnées du projet sont absentes ou invalides.")
        for field in ("artist", "album", "year"):
            if not isinstance(metadata.get(field), str):
                raise ValueError(f"La métadonnée « {field} » doit être du texte.")
            metadata[field] = cls.fix_mojibake(metadata[field])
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
            raise ValueError(f"Préréglage de mastering non pris en charge : {mastering_preset!r}.")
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
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"Le paramètre « {field} » de la pochette est invalide.")
        try:
            cover_crop_offset = float(cover_crop_offset)
            cover_crop_offset_y = float(cover_crop_offset_y)
            cover_zoom = float(cover_zoom)
        except (OverflowError, ValueError):
            raise ValueError("Les paramètres de cadrage de la pochette sont invalides.") from None
        if not all(math.isfinite(v) for v in (cover_crop_offset, cover_crop_offset_y, cover_zoom)):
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
            start, end = float(start), float(end)
            if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
                raise ValueError(f"Les données de la piste {index} sont invalides.")
            segments.append((start, end, cls.fix_mojibake(title), enabled))

        raw_markers = project.get("markers", [])
        if not isinstance(raw_markers, list):
            raise ValueError("La liste des marqueurs du projet est invalide.")
        markers = []
        for index, marker in enumerate(raw_markers, 1):
            if isinstance(marker, bool) or not isinstance(marker, (int, float)):
                raise ValueError(f"Le marqueur {index} est invalide.")
            marker = float(marker)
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
            "markers": cls.normalize_markers(markers),
        }

    # --- EXTRACTION AUDIO & EXPORT ATOMIQUE ---
    def export_segments(self, settings: dict, crop_rect_fn, progress_cb=None) -> str:
        export_segments = [seg for seg in settings["segments"] if seg[3]]
        if not export_segments:
            raise ValueError("Aucune piste n'est cochée pour l'export.")

        ffm, _ = self.ensure_ffmpeg(progress_cb)
        fmt = settings["format"]
        if fmt not in EXPORT_FORMATS:
            raise ValueError(f"Format d'export invalide : {fmt!r}.")
        mastering_preset = settings.get("mastering_preset", MASTERING_PRESETS[0])
        if mastering_preset not in MASTERING_PRESET_FILTERS:
            raise ValueError(f"Préréglage de mastering non pris en charge : {mastering_preset!r}.")

        copy_mode = fmt == DIRECT_COPY_FORMAT
        source_file = settings["source_file"]
        cover_path = settings["cover_path"]
        output_ext = os.path.splitext(source_file)[1].lstrip(".").lower() if copy_mode else fmt
        if not output_ext:
            raise ValueError("Impossible de déterminer l'extension du fichier audio source pour la copie directe.")

        artist = settings["artist"]
        album = settings["album"] or os.path.splitext(os.path.basename(source_file))[0]
        year = settings["year"]

        out_dir = os.path.join(
            settings["output_dir"],
            self.sanitize_filename(f"{artist} - {album}" if artist else album),
        )
        os.makedirs(out_dir, exist_ok=True)

        cov = None
        if cover_path and os.path.isfile(cover_path) and output_ext in COVER_COMPATIBLE_FORMATS:
            cov = os.path.join(out_dir, "cover.jpg")
            fd, tmp_cov = tempfile.mkstemp(prefix=".concert_splitter_cover-", suffix=".jpg", dir=out_dir)
            os.close(fd)
            try:
                crop_x, crop_y, crop_side = crop_rect_fn(
                    cover_path, settings.get("cover_crop_state", (0.0, 0.0, 1.0))
                )
                cover_filter = (
                    f"crop={crop_side}:{crop_side}:{crop_x}:{crop_y},"
                    "scale=800:800:flags=lanczos,unsharp=3:3:0.35"
                )
                subprocess.run(
                    [ffm, "-y", "-v", "error", "-i", cover_path, "-vf", cover_filter, tmp_cov],
                    check=True,
                    **popen_kwargs(),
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
            if progress_cb:
                progress_cb((i - 1) / tot, f"Extraction ({i}/{tot}) : {title}.{output_ext}", False)

            af = []
            if not copy_mode:
                if settings.get("trim_silence", False):
                    af.append(
                        "silenceremove=start_periods=1:start_duration=0.1:"
                        "start_threshold=-55dB:detection=peak,areverse,"
                        "silenceremove=start_periods=1:start_duration=0.1:"
                        "start_threshold=-55dB:detection=peak,areverse"
                    )
                mastering_filter = MASTERING_PRESET_FILTERS[mastering_preset]
                if mastering_filter:
                    af.append(mastering_filter)
                if settings["normalize"]:
                    af.append("loudnorm=I=-16:TP=-1.5:LRA=11")
                if settings["fade"] and (e - s) > 2.0:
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
                cover_args = ["-map", "0:a", "-map", "1:v", "-c:v", "mjpeg", "-disposition:v", "attached_pic"]
                if output_ext in ("mp3", "m4a", "flac"):
                    cover_args.extend(["-id3v2_version", "3"])
                cmd = [
                    ffm, "-y", "-v", "error", "-ss", str(s), "-to", str(e),
                    "-i", source_file, "-i", cov, *cover_args, *af_args, *meta, *cargs, out_f,
                ]
            else:
                cmd = [
                    ffm, "-y", "-v", "error", "-ss", str(s), "-to", str(e),
                    "-i", source_file, "-vn", *af_args, *meta, *cargs, out_f,
                ]

            fd, tmp_out = tempfile.mkstemp(prefix=".concert_splitter-", suffix=f".{output_ext}", dir=out_dir)
            os.close(fd)
            cmd[-1] = tmp_out
            try:
                subprocess.run(cmd, check=True, **popen_kwargs())
                os.replace(tmp_out, out_f)
            finally:
                if os.path.exists(tmp_out):
                    os.remove(tmp_out)

        return out_dir
