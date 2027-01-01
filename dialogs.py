import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from PySide6.QtCore import Qt, QObject, QSize, QThread, Signal
from PySide6.QtGui import QIcon, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core_engine import APP_VERSION, ConcertEngine, get_resource_path
from widgets import CoverCanvasWidget


_RUNNING_THREADS: list[QThread] = []


class _ItunesSearchWorker(QObject):
    finished = Signal(int, list, str)

    def __init__(self, generation: int, query: str):
        super().__init__()
        self.generation = generation
        self.query = query

    def run(self):
        try:
            api_url = (
                "https://itunes.apple.com/search?term="
                f"{urllib.parse.quote_plus(self.query)}&entity=album&limit=12"
            )
            with urllib.request.urlopen(api_url, timeout=8) as req:
                data = json.loads(req.read().decode("utf-8"))
            results = data.get("results", [])
            loaded = []
            for item in results:
                art_url = item.get("artworkUrl100", "")
                if not art_url:
                    continue
                hi_res_url = art_url.replace("100x100bb", "800x800bb")
                title_lbl = f"{item.get('artistName', '')}\n{item.get('collectionName', '')}"
                with urllib.request.urlopen(art_url, timeout=5) as img_req:
                    img_bytes = img_req.read()
                img = QImage.fromData(img_bytes)
                if img.isNull():
                    continue
                loaded.append((img, title_lbl, hi_res_url, "itunes"))
            self.finished.emit(self.generation, loaded, "")
        except Exception as err:
            self.finished.emit(self.generation, [], f"Erreur de recherche : {err}")


class WebCoverDialog(QDialog):
    """Recherche de pochette (iTunes + Google Images + collage multiple Ctrl+V)."""

    def __init__(
        self,
        parent,
        default_query: str,
        temp_dir: str,
        web_cover_candidates: list,
        current_cover_path: str | None,
        original_crop: tuple[float, float, float],
    ):
        super().__init__(parent)
        self.setWindowTitle("Rechercher une pochette en ligne")
        self.resize(620, 470)

        self.temp_dir = temp_dir
        self.web_cover_candidates = web_cover_candidates
        self.current_cover_path = current_cover_path
        self.original_crop = original_crop

        self.selected_source: str | None = None
        self.selected_path: str | None = None
        self.selected_url: str | None = None
        self.applied_cover_path: str | None = None
        self.applied_crop: tuple[float, float, float] = original_crop

        self._search_generation = 0
        self._clipboard_counter = 0
        self._clipboard_images: dict[str, QImage] = {}
        self._active_threads: list[QThread] = []

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        # Barre de recherche
        search_row = QHBoxLayout()
        self.entry_q = QLineEdit(default_query)
        self.entry_q.setPlaceholderText("Artiste et titre de l'album...")
        self.entry_q.returnPressed.connect(self._do_search)
        search_row.addWidget(self.entry_q, 1)

        self.btn_search = QPushButton("Rechercher")
        self.btn_search.setDefault(True)
        self.btn_search.clicked.connect(self._do_search)
        search_row.addWidget(self.btn_search)

        self.btn_google = QPushButton("Google Images ↗")
        self.btn_google.clicked.connect(self._open_google)
        search_row.addWidget(self.btn_google)
        layout.addLayout(search_row)

        self.lbl_info = QLabel(
            "Sélectionnez une pochette ou collez une image (Ctrl+V). "
            "Glisser : cadrer • Molette : zoom • Double-clic : recentrer."
        )
        self.lbl_info.setWordWrap(True)
        layout.addWidget(self.lbl_info)

        # Zone centrale : Aperçu carré 240x240 à gauche + Galerie à droite
        center_row = QHBoxLayout()
        center_row.setSpacing(10)

        self.preview_area = CoverCanvasWidget(size=240, parent=self)
        self.preview_area.set_crop_state(*original_crop)
        center_row.addWidget(self.preview_area, 0, Qt.AlignmentFlag.AlignTop)

        self.gallery = QListWidget()
        self.gallery.setViewMode(QListView.ViewMode.IconMode)
        self.gallery.setIconSize(QSize(110, 110))
        self.gallery.setGridSize(QSize(138, 158))
        self.gallery.setResizeMode(QListView.ResizeMode.Adjust)
        self.gallery.setMovement(QListView.Movement.Static)
        self.gallery.setWordWrap(True)
        self.gallery.itemSelectionChanged.connect(self._on_selection_changed)
        center_row.addWidget(self.gallery, 1)
        layout.addLayout(center_row, 1)

        # Bas de fenêtre : Coller + Annuler / Appliquer
        bottom_row = QHBoxLayout()
        self.btn_paste = QPushButton("📋 Coller l'image copiée")
        self.btn_paste.setToolTip("Coller depuis le presse-papiers (Ctrl+V), puis cadrer l'image.")
        self.btn_paste.clicked.connect(self._paste_clipboard_image)
        bottom_row.addWidget(self.btn_paste)
        bottom_row.addStretch(1)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        button_box.button(QDialogButtonBox.StandardButton.Cancel).setText("Annuler")
        button_box.button(QDialogButtonBox.StandardButton.Ok).setText("Appliquer la sélection")
        button_box.accepted.connect(self._on_accept)
        button_box.rejected.connect(self.reject)
        bottom_row.addWidget(button_box)
        layout.addLayout(bottom_row)

        paste_shortcut = QShortcut(QKeySequence.StandardKey.Paste, self)
        paste_shortcut.activated.connect(self._paste_clipboard_image)

        self._restore_existing_candidates()
        if default_query and not self.web_cover_candidates:
            self._do_search()

    def _restore_existing_candidates(self):
        current_norm = (
            os.path.normcase(os.path.abspath(self.current_cover_path))
            if self.current_cover_path
            else None
        )
        item_to_select = None
        for cand in self.web_cover_candidates:
            if cand["source"] == "clipboard":
                self._clipboard_images[cand["reference"]] = cand["image"]
            item = self._add_candidate_item(cand)
            cand_path = (
                cand["reference"] if cand["source"] == "clipboard" else cand.get("applied_path")
            )
            if (
                cand_path
                and current_norm
                and os.path.normcase(os.path.abspath(cand_path)) == current_norm
            ):
                item_to_select = item

        if item_to_select is not None:
            self.gallery.setCurrentItem(item_to_select)
            self.gallery.scrollToItem(item_to_select)

    def _remember_candidate(self, label: str, reference: str, source: str, image: QImage) -> dict:
        cand = next(
            (
                c
                for c in self.web_cover_candidates
                if c["source"] == source and c["reference"] == reference
            ),
            None,
        )
        if cand is None:
            cand = {
                "label": label,
                "reference": reference,
                "source": source,
                "image": image,
                "applied_path": reference if source == "clipboard" else None,
            }
            self.web_cover_candidates.append(cand)
        else:
            cand["label"] = label
            cand["image"] = image
        return cand

    def _add_candidate_item(self, cand: dict, insert_top: bool = False) -> QListWidgetItem:
        for idx in range(self.gallery.count()):
            existing = self.gallery.item(idx)
            data = existing.data(Qt.ItemDataRole.UserRole)
            if data and data["reference"] == cand["reference"] and data["source"] == cand["source"]:
                return existing

        pix = QPixmap.fromImage(cand["image"]).scaled(
            110, 110, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        item = QListWidgetItem(QIcon(pix), cand["label"])
        item.setData(Qt.ItemDataRole.UserRole, cand)
        if insert_top:
            self.gallery.insertItem(0, item)
        else:
            self.gallery.addItem(item)
        return item

    def _open_google(self):
        q = urllib.parse.quote_plus(self.entry_q.text().strip() + " album cover")
        webbrowser.open(f"https://www.google.com/search?tbm=isch&q={q}")

    def _do_search(self):
        q = self.entry_q.text().strip()
        if not q:
            return
        self._search_generation += 1
        gen = self._search_generation
        self.btn_search.setEnabled(False)
        self.lbl_info.setText("Recherche en cours...")

        thread = QThread()
        _RUNNING_THREADS.append(thread)
        thread.finished.connect(
            lambda t=thread: _RUNNING_THREADS.remove(t)
            if t in _RUNNING_THREADS
            else None
        )
        worker = _ItunesSearchWorker(gen, q)
        thread._worker = worker
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_search_finished)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._active_threads.append(thread)
        thread.start()

    def _on_search_finished(self, generation: int, loaded: list, error_msg: str):
        if generation != self._search_generation:
            return
        self.btn_search.setEnabled(True)
        if error_msg:
            self.lbl_info.setText(error_msg)
            return
        for img, title_lbl, hi_res_url, source in loaded:
            cand = self._remember_candidate(title_lbl, hi_res_url, source, img)
            self._add_candidate_item(cand)
        self.lbl_info.setText(
            f"{len(loaded)} pochettes trouvées. Sélectionnez une image pour la cadrer."
            if loaded
            else "Aucun résultat. Essayez Google Images ↗"
        )

    def _on_selection_changed(self):
        items = self.gallery.selectedItems()
        if not items:
            return
        cand = items[0].data(Qt.ItemDataRole.UserRole)
        if not isinstance(cand, dict):
            return
        source = cand.get("source")
        ref = cand.get("reference")
        applied_path = cand.get("applied_path")

        matches_current = (
            applied_path
            and self.current_cover_path
            and os.path.normcase(os.path.abspath(applied_path))
            == os.path.normcase(os.path.abspath(self.current_cover_path))
        )

        if source == "clipboard":
            img = self._clipboard_images.get(ref, cand.get("image"))
            selected_source = "clipboard"
            selected_path = ref
            selected_url = None
        else:
            img = cand.get("image")
            selected_source = "itunes"
            selected_path = None
            selected_url = ref

        if img is None or img.isNull():
            return

        self.selected_source = selected_source
        self.selected_path = selected_path
        self.selected_url = selected_url

        if matches_current:
            self.preview_area.set_crop_state(*self.original_crop)
        self.preview_area.set_image(img, reset_crop=not matches_current)
        self.lbl_info.setText("Image sélectionnée. Glissez pour cadrer, molette pour zoomer.")

    def _paste_clipboard_image(self):
        clipboard = QApplication.clipboard()
        img = clipboard.image()
        if img.isNull():
            img = clipboard.pixmap().toImage()
        img = img.convertToFormat(QImage.Format.Format_RGBA8888)
        if img.isNull():
            self.lbl_info.setText(
                "Aucune image dans le presse-papiers. Copiez une image depuis Google Images puis réessayez."
            )
            return

        self._clipboard_counter += 1
        dest_cover = os.path.join(self.temp_dir, f"clipboard_cover_{self._clipboard_counter}.png")
        while os.path.exists(dest_cover):
            self._clipboard_counter += 1
            dest_cover = os.path.join(self.temp_dir, f"clipboard_cover_{self._clipboard_counter}.png")

        if not img.save(dest_cover, "PNG"):
            self.lbl_info.setText("Impossible d'enregistrer l'image copiée.")
            return

        self._clipboard_images[dest_cover] = img
        cand = self._remember_candidate("Image collée", dest_cover, "clipboard", img)
        item = self._add_candidate_item(cand, insert_top=True)
        self.gallery.setCurrentItem(item)
        self.gallery.scrollToItem(item)

    def _on_accept(self):
        self._search_generation += 1
        self.applied_crop = self.preview_area.get_crop_state()
        if self.selected_source == "clipboard" and self.selected_path:
            self.applied_cover_path = self.selected_path
            self.accept()
        elif self.selected_source == "itunes" and self.selected_url:
            dest_cover = os.path.join(self.temp_dir, "web_cover.jpg")
            try:
                urllib.request.urlretrieve(self.selected_url, dest_cover)
                for cand in self.web_cover_candidates:
                    if cand["source"] == "itunes":
                        cand["applied_path"] = (
                            dest_cover if cand["reference"] == self.selected_url else None
                        )
                self.applied_cover_path = dest_cover
                self.accept()
            except Exception as err:
                QMessageBox.critical(self, "Erreur", f"Impossible de télécharger l'image : {err}")
        else:
            self.accept()


class _SetlistSearchWorker(QObject):
    finished = Signal(int, list, str)

    def __init__(self, generation: int, url: str):
        super().__init__()
        self.generation = generation
        self.url = url

    def run(self):
        results = []
        message = (
            "Aucun résultat exploitable. Cliquez sur « Setlist.fm ↗ » "
            "pour ouvrir la recherche et coller la liste manuellement."
        )
        try:
            page_html = ConcertEngine.fetch_setlist_fm_page(self.url)
            results = ConcertEngine.parse_setlist_fm_search_results(page_html)
        except urllib.error.HTTPError as error:
            message = (
                f"Recherche Setlist.fm impossible (HTTP {error.code}). "
                "Cliquez sur « Setlist.fm ↗ » pour continuer dans votre navigateur."
            )
        except Exception as error:
            message = (
                f"Recherche Setlist.fm impossible : {error}. Cliquez sur "
                "« Setlist.fm ↗ » pour continuer dans votre navigateur."
            )
        self.finished.emit(self.generation, results, message)


class _SetlistLoadWorker(QObject):
    finished = Signal(int, str, list, str)

    def __init__(self, generation: int, url: str):
        super().__init__()
        self.generation = generation
        self.url = url

    def run(self):
        titles = []
        error_message = (
            "Aucun titre exploitable. Cliquez sur « Setlist.fm ↗ » "
            "pour ouvrir la setlist et coller les titres manuellement."
        )
        try:
            page_html = ConcertEngine.fetch_setlist_fm_page(self.url)
            titles = ConcertEngine.parse_setlist_fm_songs(page_html)
        except urllib.error.HTTPError as error:
            error_message = (
                f"Chargement Setlist.fm impossible (HTTP {error.code}). "
                "Ouvrez la setlist dans votre navigateur et collez les titres manuellement."
            )
        except Exception as error:
            error_message = (
                f"Chargement Setlist.fm impossible : {error}. Ouvrez la "
                "setlist dans votre navigateur et collez les titres."
            )
        self.finished.emit(self.generation, self.url, titles, error_message)


class _CleanTracklistTextEdit(QPlainTextEdit):
    """Zone de texte qui nettoie automatiquement les setlists collées."""

    def insertFromMimeData(self, source):
        if source.hasText():
            cleaned = ConcertEngine.clean_setlist_ui_text(source.text())
            self.insertPlainText(cleaned)
        else:
            super().insertFromMimeData(source)


class TracklistDialog(QDialog):
    """Fenêtre d'import de tracklist par copier-coller ou recherche Setlist.fm."""

    def __init__(self, parent, track_count: int, artist: str, album: str, year: str, apply_callback):
        super().__init__(parent)
        self.setWindowTitle("Coller une liste de titres (Tracklist)")
        self.resize(580, 460)
        self.apply_callback = apply_callback
        self._search_gen = 0
        self._load_gen = 0
        self._threads: list[QThread] = []

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        lbl_intro = QLabel(
            f"Collez une tracklist (avec minutages pour recréer les pistes, "
            f"sinon titres seuls — {track_count} pistes actuelles) :"
        )
        lbl_intro.setWordWrap(True)
        layout.addWidget(lbl_intro)

        default_query = f"{artist} {year}".strip() if year else f"{artist} {album}".strip()

        search_row = QHBoxLayout()
        self.search_entry = QLineEdit(default_query)
        self.search_entry.setPlaceholderText("Artiste, lieu ou année (ex. Gregory Porter 2026)...")
        self.search_entry.returnPressed.connect(self._search_setlists)
        search_row.addWidget(self.search_entry, 1)

        self.btn_search = QPushButton("🔍 Chercher")
        self.btn_search.clicked.connect(self._search_setlists)
        search_row.addWidget(self.btn_search)

        self.btn_browser = QPushButton("Setlist.fm ↗")
        self.btn_browser.clicked.connect(
            lambda: webbrowser.open(self._make_search_url(self.search_entry.text().strip()))
        )
        search_row.addWidget(self.btn_browser)
        layout.addLayout(search_row)

        results_row = QHBoxLayout()
        self.results_combo = QComboBox()
        self.results_combo.setVisible(False)
        self.results_combo.currentIndexChanged.connect(self._on_result_selected)
        results_row.addWidget(self.results_combo, 1)

        self.status_label = QLabel("")
        results_row.addWidget(self.status_label, 1)
        layout.addLayout(results_row)

        self.text_edit = _CleanTracklistTextEdit()
        self.text_edit.setMinimumHeight(200)
        layout.addWidget(self.text_edit, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Annuler")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Appliquer")
        buttons.accepted.connect(self._on_apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @staticmethod
    def _make_search_url(query: str) -> str:
        return "https://www.setlist.fm/search?query=" + urllib.parse.quote_plus(query)

    def _search_setlists(self):
        query = self.search_entry.text().strip()
        if not query:
            self.status_label.setText("Saisissez un artiste, un lieu ou une année.")
            return
        self._search_gen += 1
        gen = self._search_gen
        self._load_gen += 1
        self.results_combo.blockSignals(True)
        self.results_combo.clear()
        self.results_combo.setVisible(False)
        self.results_combo.blockSignals(False)
        self.status_label.setText("Recherche de concerts sur Setlist.fm…")
        self.btn_search.setEnabled(False)

        thread = QThread()
        _RUNNING_THREADS.append(thread)
        thread.finished.connect(
            lambda t=thread: _RUNNING_THREADS.remove(t)
            if t in _RUNNING_THREADS
            else None
        )
        worker = _SetlistSearchWorker(gen, self._make_search_url(query))
        thread._worker = worker
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_search_finished)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._threads.append(thread)
        thread.start()

    def _on_search_finished(self, generation: int, results: list, message: str):
        if generation != self._search_gen:
            return
        self.btn_search.setEnabled(True)
        self.results_combo.blockSignals(True)
        self.results_combo.clear()
        if results:
            self.results_combo.addItem("— Sélectionnez un concert —", "")
            for url, label in results:
                self.results_combo.addItem(label, url)
            self.results_combo.setVisible(True)
            self.status_label.setText(f"{len(results)} concert(s) trouvé(s).")
        else:
            self.results_combo.setVisible(False)
            self.status_label.setText(message)
        self.results_combo.blockSignals(False)

    def _on_result_selected(self, index: int):
        setlist_url = self.results_combo.itemData(index)
        if not setlist_url:
            return
        self._load_gen += 1
        gen = self._load_gen
        self.status_label.setText("Chargement de la setlist…")

        thread = QThread()
        _RUNNING_THREADS.append(thread)
        thread.finished.connect(
            lambda t=thread: _RUNNING_THREADS.remove(t)
            if t in _RUNNING_THREADS
            else None
        )
        worker = _SetlistLoadWorker(gen, setlist_url)
        thread._worker = worker
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_setlist_loaded)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._threads.append(thread)
        thread.start()

    def _on_setlist_loaded(self, generation: int, url: str, titles: list, error_message: str):
        if generation != self._load_gen or self.results_combo.currentData() != url:
            return
        if titles:
            self.text_edit.setPlainText("\n".join(titles))
            self.status_label.setText(f"{len(titles)} titre(s) chargé(s) dans la liste.")
        else:
            self.status_label.setText(error_message)

    def _on_apply(self):
        raw = ConcertEngine.clean_setlist_ui_text(self.text_edit.toPlainText())
        if self.apply_callback(raw):
            self._search_gen += 1
            self._load_gen += 1
            self.accept()


class SplitTrackDialog(QDialog):
    """Dialogue de scission d'une piste avec glissière et pré-écoute Avant/Après."""

    def __init__(self, parent, title: str, start: float, end: float, default_cut: float, play_snippet_fn, stop_fn):
        super().__init__(parent)
        self.setWindowTitle("Scinder la piste en deux")
        self.resize(450, 220)
        self.start = start
        self.end = end
        self.play_snippet_fn = play_snippet_fn
        self.stop_fn = stop_fn
        self.chosen_cut_sec: float | None = None

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        lbl = QLabel(
            f"Piste : {title}\n"
            f"Intervalle : {ConcertEngine.format_time(start)} → {ConcertEngine.format_time(end)} "
            f"(Durée : {ConcertEngine.format_time(end - start)})"
        )
        layout.addWidget(lbl)

        input_row = QHBoxLayout()
        input_row.addWidget(QLabel("Point de coupe (MM:SS ou HH:MM:SS) :"))
        self.entry_cut = QLineEdit(ConcertEngine.format_time(default_cut))
        self.entry_cut.setMaximumWidth(110)
        self.entry_cut.returnPressed.connect(self._on_accept)
        input_row.addWidget(self.entry_cut)
        input_row.addStretch(1)
        layout.addLayout(input_row)

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setMinimum(int(round(start + 2.0)))
        self.slider.setMaximum(int(round(end - 2.0)))
        self.slider.setValue(int(round(default_cut)))
        self.slider.valueChanged.connect(
            lambda val: self.entry_cut.setText(ConcertEngine.format_time(float(val)))
        )
        layout.addWidget(self.slider)

        listen_row = QHBoxLayout()
        btn_before = QPushButton("▶ Écouter avant (5s)")
        btn_before.clicked.connect(lambda: self._play("before"))
        listen_row.addWidget(btn_before)

        btn_after = QPushButton("▶ Écouter après (5s)")
        btn_after.clicked.connect(lambda: self._play("after"))
        listen_row.addWidget(btn_after)

        listen_row.addStretch(1)
        btn_stop = QPushButton("■")
        btn_stop.clicked.connect(self.stop_fn)
        listen_row.addWidget(btn_stop)
        layout.addLayout(listen_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Annuler")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Scinder ici")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _play(self, mode: str):
        try:
            cut_val = float(ConcertEngine.parse_time(self.entry_cut.text()))
        except ValueError:
            return
        dur = min(5.0, cut_val - self.start) if mode == "before" else min(5.0, self.end - cut_val)
        p_start = max(self.start, cut_val - dur) if mode == "before" else cut_val
        if dur > 0.2:
            self.play_snippet_fn(p_start, dur)

    def _on_accept(self):
        try:
            cut_sec = float(ConcertEngine.parse_time(self.entry_cut.text()))
            if not (self.start + 1.0 < cut_sec < self.end - 1.0):
                raise ValueError("Le point de coupe doit être situé à l'intérieur de la piste.")
            self.chosen_cut_sec = cut_sec
            self.accept()
        except ValueError as err:
            QMessageBox.critical(self, "Erreur", str(err))

    def closeEvent(self, event):
        self.stop_fn()
        super().closeEvent(event)


class ShortcutsDialog(QDialog):
    """Fenêtre récapitulative des raccourcis clavier."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Raccourcis clavier")
        self.resize(560, 480)

        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container = QWidget()
        grid = QGridLayout(container)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)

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
                (("I / O", "Caler le début ou la fin de la piste sélectionnée."),),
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
                "Application & Galerie",
                (
                    ("Ctrl + ?", "Afficher cette fenêtre de raccourcis."),
                    ("Ctrl + V", "Coller les images copiées dans la galerie de pochettes."),
                ),
            ),
        )

        row = 0
        for section_title, items in sections:
            heading = QLabel(f"<b>{section_title.upper()}</b>")
            grid.addWidget(heading, row, 0, 1, 2)
            row += 1
            for keys, desc in items:
                k_lbl = QLabel(f"<code>{keys}</code>")
                k_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
                d_lbl = QLabel(desc)
                d_lbl.setWordWrap(True)
                grid.addWidget(k_lbl, row, 0)
                grid.addWidget(d_lbl, row, 1)
                row += 1
            row += 1

        scroll.setWidget(container)
        layout.addWidget(scroll)

        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btn_box.button(QDialogButtonBox.StandardButton.Close).setText("Fermer")
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)


class AboutDialog(QDialog):
    """Fenêtre À propos native."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("À propos de ConcertSplitter")
        self.setFixedSize(410, 360)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(20, 20, 20, 16)

        logo_lbl = QLabel()
        logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_path = get_resource_path("concertsplitter.png")
        if os.path.isfile(icon_path):
            pix = QPixmap(icon_path).scaled(
                96, 96, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            logo_lbl.setPixmap(pix)
        layout.addWidget(logo_lbl)

        title = QLabel(f"<h3>ConcertSplitter v{APP_VERSION}</h3>")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)

        desc = QLabel("Découpez, organisez et exportez les pistes de vos concerts.")
        desc.setWordWrap(True)
        desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(desc)

        repo_link = QLabel(
            '<a href="https://github.com/Phigen/ConcertSplitter">Dépôt GitHub • Phigen/ConcertSplitter</a>'
        )
        repo_link.setOpenExternalLinks(True)
        repo_link.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(repo_link)

        layout.addStretch(1)

        credits = QLabel(
            "<b>Créé par Phigen</b><br>"
            "<small>(avec l'assistance de Google Gemini et GitHub Copilot) • Licence MIT</small>"
        )
        credits.setAlignment(Qt.AlignmentFlag.AlignCenter)
        credits.setWordWrap(True)
        layout.addWidget(credits)

        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btn_box.button(QDialogButtonBox.StandardButton.Close).setText("Fermer")
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)
