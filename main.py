import base64
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QIcon, QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core_engine import (
    APP_VERSION,
    BROWSER_COOKIE_CHOICES,
    DIRECT_COPY_FORMAT,
    EXPORT_FORMATS,
    MASTERING_PRESET_FILTERS,
    MASTERING_PRESETS,
    ConcertEngine,
    VideoDownloadError,
    get_app_cache_dir,
    get_default_music_dir,
    get_resource_path,
    open_folder_native,
    popen_kwargs,
    terminate_process_group,
)
from dialogs import (
    AboutDialog,
    ShortcutsDialog,
    SplitTrackDialog,
    TracklistDialog,
    WebCoverDialog,
)
from widgets import (
    CoverCanvasWidget,
    WaveformWidget,
    compute_cover_crop_from_file,
)


class ConcertSplitterMainWindow(QMainWindow):
    _progressUpdated = Signal(object, object, bool)
    _buttonsEnabledChanged = Signal(bool)
    _errorOccurred = Signal(str, str)
    _videoDownloadError = Signal(str)
    _coverUpdated = Signal(object, bool)
    _metadataAutofilled = Signal(str, str, str)
    _analysisFinished = Signal(list, float, list)
    _extractionFinished = Signal(str, int)
    _projectLoaded = Signal(dict, float, list)
    _previewStarted = Signal(float, float, int, bool)
    _previewFinished = Signal(bool)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"ConcertSplitter v{APP_VERSION}")

        icon_path = get_resource_path("concertsplitter.png")
        if os.path.isfile(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        self.temp_dir = tempfile.mkdtemp(prefix="concert_dl_")
        self.engine = ConcertEngine(self.temp_dir)

        self._restoring_project_data = False
        self._last_analyzed_source = None
        self._autosave_session_restored = False
        self.default_year = ""
        self._autosave_path = os.path.join(get_app_cache_dir(), "autosave.csplit.json")
        self._autosave_generation = 0
        self._autosave_state_lock = threading.Lock()
        self._autosave_write_lock = threading.Lock()
        self._autosave_suspended = False
        self._autosave_dirty = False
        self._autosave_clear_requested = False
        self._extraction_succeeded = False
        self._closing = False

        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.timeout.connect(self._on_autosave_timer)

        self._cover_base64_key = None
        self._cover_base64_cache = None
        self._cover_base64_lock = threading.Lock()
        self._year_manually_modified = False
        self._setting_year_programmatically = False

        self.current_target_file: str | None = None
        self.current_cover_path: str | None = None
        self.web_cover_candidates: list = []
        self.current_project_path: str | None = None
        self.last_output_folder: str | None = None

        self.total_duration: float = 0.0
        self.detected_segments: list[tuple[float, float, str, bool]] = []
        self.markers: list[float] = []
        self._last_added_marker: float | None = None
        self.undo_stack: list = []
        self.selected_track_idx: int = -1
        self._updating_table: bool = False

        self.preview_process = None
        self.playback_started_at = None
        self.playback_start_position = None
        self.playback_end_position = None
        self.active_preview_mode = None
        self.preview_lock = threading.Lock()
        self.preview_generation = 0

        self.playback_timer = QTimer(self)
        self.playback_timer.setInterval(40)
        self.playback_timer.timeout.connect(self._on_playback_tick)

        self._status_generation = 0

        self._connect_signals()
        self._build_menu_bar()
        self._build_ui()
        self._setup_shortcuts()

        self._apply_macos_style()
        QTimer.singleShot(600, self._restore_autosave_if_available)
        self.adjustSize()
        self.setMinimumSize(
            max(1040, self.sizeHint().width()), self.sizeHint().height()
        )

    def _connect_signals(self):
        self._progressUpdated.connect(self._set_progress)
        self._buttonsEnabledChanged.connect(self._set_buttons_enabled)
        self._errorOccurred.connect(lambda title, msg: QMessageBox.critical(self, title, msg))
        self._videoDownloadError.connect(self._on_video_download_error_ui)
        self._coverUpdated.connect(self.update_cover_preview)
        self._metadataAutofilled.connect(self._on_metadata_autofilled_ui)
        self._analysisFinished.connect(self._on_analysis_finished_ui)
        self._extractionFinished.connect(self._on_extraction_finished_ui)
        self._projectLoaded.connect(self._on_project_loaded_ui)
        self._previewStarted.connect(self._on_preview_started_ui)
        self._previewFinished.connect(self._finish_preview_ui)

    def _build_menu_bar(self):
        menubar = self.menuBar()

        file_menu = menubar.addMenu("&Fichier")
        act_open = QAction("Ouvrir un projet...", self)
        act_open.setShortcut(QKeySequence.StandardKey.Open)
        act_open.triggered.connect(self._on_open_project_clicked)
        file_menu.addAction(act_open)

        act_save = QAction("Enregistrer le projet", self)
        act_save.setShortcut(QKeySequence.StandardKey.Save)
        act_save.triggered.connect(self._on_save_project_clicked)
        file_menu.addAction(act_save)

        file_menu.addSeparator()
        act_quit = QAction("Quitter", self)
        act_quit.setMenuRole(QAction.MenuRole.QuitRole)
        act_quit.setShortcut(QKeySequence.StandardKey.Quit)
        act_quit.triggered.connect(self.close)
        file_menu.addAction(act_quit)

        tools_menu = menubar.addMenu("&Outils")
        act_update = QAction("🔄 Mettre à jour le moteur vidéo (yt-dlp & Deno)", self)
        act_update.triggered.connect(self._on_update_ytdlp_clicked)
        tools_menu.addAction(act_update)

        help_menu = menubar.addMenu("&Aide")
        act_shortcuts = QAction("Raccourcis clavier (Ctrl+?)", self)
        act_shortcuts.triggered.connect(lambda: ShortcutsDialog(self).exec())
        help_menu.addAction(act_shortcuts)

        act_repo = QAction("Dépôt GitHub", self)
        act_repo.triggered.connect(
            lambda: __import__("webbrowser").open("https://github.com")
        )
        help_menu.addAction(act_repo)

        help_menu.addSeparator()
        act_about = QAction("À propos de ConcertSplitter", self)
        act_about.setMenuRole(QAction.MenuRole.AboutRole)
        act_about.triggered.connect(lambda: AboutDialog(self).exec())
        help_menu.addAction(act_about)

    def _build_cookies_menu(self):
        self.selected_browser_cookie = BROWSER_COOKIE_CHOICES[0]
        self._cookie_actions: dict[str, QAction] = {}
        self._cookie_menu = QMenu(self)
        self._cookie_action_group = QActionGroup(self)
        self._cookie_action_group.setExclusive(True)

        for choice in BROWSER_COOKIE_CHOICES:
            action = QAction(choice, self)
            action.setCheckable(True)
            self._cookie_action_group.addAction(action)
            self._cookie_menu.addAction(action)
            self._cookie_actions[choice] = action

        self._cookie_action_group.triggered.connect(self._on_cookie_action_triggered)
        self.btn_cookies.setMenu(self._cookie_menu)
        self._select_browser_cookie(self.selected_browser_cookie)

    def _select_browser_cookie(self, choice: str):
        self._cookie_actions[choice].setChecked(True)
        self.selected_browser_cookie = choice
        self.btn_cookies.setToolTip(f"Session de cookies : {choice}")

    def _on_cookie_action_triggered(self, action: QAction):
        self._select_browser_cookie(action.text())
        self._schedule_autosave()

    def _make_section_label(self, text: str) -> QLabel:
        lbl = QLabel(f"<b>{text.upper()}</b>")
        lbl.setStyleSheet("font-size: 11px; opacity: 0.75; margin-top: 4px; margin-bottom: 4px;")
        return lbl

    def _make_separator(self) -> QFrame:
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(QFrame.Shadow.Sunken)
        return line

    def _build_ui(self):
        central_widget = QWidget()
        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        self.setCentralWidget(central_widget)

        # =====================================================================
        # COLONNE GAUCHE : SIDEBAR RÉGLAGES
        # =====================================================================
        sidebar_widget = QWidget()
        sidebar_widget.setFixedWidth(365)
        sidebar = QVBoxLayout(sidebar_widget)
        sidebar.setContentsMargins(10, 8, 10, 14)
        sidebar.setSpacing(4)
        main_layout.addWidget(sidebar_widget)

        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.VLine)
        divider.setFrameShadow(QFrame.Shadow.Sunken)
        main_layout.addWidget(divider)

        # Boutons Projet
        proj_row = QHBoxLayout()
        self.btn_open_project = QPushButton("📂 Ouvrir projet")
        self.btn_open_project.setToolTip("Ouvrir une session de travail (.csplit.json).")
        self.btn_open_project.clicked.connect(self._on_open_project_clicked)
        proj_row.addWidget(self.btn_open_project)

        self.btn_save_project = QPushButton("💾 Enregistrer")
        self.btn_save_project.setToolTip("Enregistrer la session de travail (Ctrl+S).")
        self.btn_save_project.clicked.connect(self._on_save_project_clicked)
        proj_row.addWidget(self.btn_save_project)
        sidebar.addLayout(proj_row)

        # 1. SOURCE
        sidebar.addWidget(self._make_section_label("1. Source du concert"))

        self.source_tabs = QTabWidget()
        # Onglet URL
        tab_url = QWidget()
        url_layout = QVBoxLayout(tab_url)
        url_layout.setContentsMargins(6, 6, 2, 6)
        url_layout.setSpacing(6)
        self.entry_url = QLineEdit()
        self.entry_url.setPlaceholderText("https://arte.tv...")
        url_row = QHBoxLayout()
        url_row.setSpacing(6)
        url_row.addWidget(self.entry_url, 1)
        self.btn_cookies = QToolButton()
        self.btn_cookies.setFixedSize(36, 36)
        self.btn_cookies.setText("🔑")
        self.btn_cookies.setStyleSheet(
            "QToolButton::menu-indicator { image: none; }"
        )
        self.btn_cookies.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        url_row.addWidget(self.btn_cookies)
        url_layout.addLayout(url_row)
        self._build_cookies_menu()
        self.source_tabs.addTab(tab_url, "URL Web")

        # Onglet Fichier local
        tab_file = QWidget()
        file_layout = QHBoxLayout(tab_file)
        file_layout.setContentsMargins(6, 6, 2, 6)
        file_layout.setSpacing(6)
        self.entry_file = QLineEdit()
        self.entry_file.setPlaceholderText("Vidéo ou fichier audio...")
        file_layout.addWidget(self.entry_file, 1)

        btn_browse_in = QPushButton("...")
        btn_browse_in.setFixedSize(36, 36)
        btn_browse_in.setToolTip("Parcourir les fichiers")
        btn_browse_in.clicked.connect(self._on_browse_input)
        file_layout.addWidget(btn_browse_in)
        self.source_tabs.addTab(tab_file, "Fichier local")
        sidebar.addWidget(self.source_tabs)

        # Dossier de sortie
        out_row = QHBoxLayout()
        out_row.setContentsMargins(0, 0, 4, 0)
        out_row.setSpacing(6)
        self.entry_out = QLineEdit(get_default_music_dir())
        self.entry_out.setToolTip("Dossier de destination")
        self.entry_out.textChanged.connect(self._schedule_autosave)
        out_row.addWidget(self.entry_out, 1)

        btn_browse_out = QPushButton("📁")
        btn_browse_out.setFixedSize(36, 36)
        btn_browse_out.setToolTip("Changer le dossier de sortie")
        btn_browse_out.clicked.connect(self._on_browse_output)
        out_row.addWidget(btn_browse_out)
        sidebar.addLayout(out_row)

        sidebar.addWidget(self._make_separator())

        # 2. MÉTHODE DE DÉCOUPAGE
        sidebar.addWidget(self._make_section_label("2. Méthode de découpage"))

        self.mode_tabs = QTabWidget()
        tab_chap = QWidget()
        chap_layout = QVBoxLayout(tab_chap)
        lbl_chap = QLabel("Utilise les chapitres intégrés au flux vidéo.")
        lbl_chap.setWordWrap(True)
        lbl_chap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        chap_layout.addWidget(lbl_chap)
        self.mode_tabs.addTab(tab_chap, "Chapitres")

        tab_sil = QWidget()
        sil_form = QFormLayout(tab_sil)
        sil_form.setContentsMargins(8, 2, 8, 2)
        sil_form.setVerticalSpacing(2)
        self.spin_thresh = QSpinBox()
        self.spin_thresh.setRange(-70, -10)
        self.spin_thresh.setValue(-35)
        self.spin_thresh.setSuffix(" dB")
        sil_form.addRow("Seuil :", self.spin_thresh)

        self.spin_dur = QDoubleSpinBox()
        self.spin_dur.setRange(0.5, 15.0)
        self.spin_dur.setSingleStep(0.5)
        self.spin_dur.setDecimals(1)
        self.spin_dur.setValue(2.5)
        self.spin_dur.setSuffix(" s")
        sil_form.addRow("Silence :", self.spin_dur)

        self.spin_min_track = QSpinBox()
        self.spin_min_track.setRange(15, 600)
        self.spin_min_track.setSingleStep(15)
        self.spin_min_track.setValue(90)
        self.spin_min_track.setSuffix(" s")
        sil_form.addRow("Piste min :", self.spin_min_track)
        self.mode_tabs.addTab(tab_sil, "Silences")
        sidebar.addWidget(self.mode_tabs)

        sidebar.addWidget(self._make_separator())

        # 3. ALBUM & POCHETTE (1:1)
        sidebar.addWidget(self._make_section_label("3. Album & Pochette (1:1)"))

        album_row = QHBoxLayout()
        album_row.setSpacing(10)

        self.cover_area = CoverCanvasWidget(size=96, parent=self)
        self.cover_area.cropChanged.connect(lambda *_: self._schedule_autosave())
        album_row.addWidget(self.cover_area, 0, Qt.AlignmentFlag.AlignTop)

        meta_col = QVBoxLayout()
        meta_col.setSpacing(4)
        self.entry_artist = QLineEdit()
        self.entry_artist.setPlaceholderText("Artiste")
        self.entry_artist.textChanged.connect(self._schedule_autosave)
        meta_col.addWidget(self.entry_artist)

        self.entry_album = QLineEdit()
        self.entry_album.setPlaceholderText("Titre de l'album")
        self.entry_album.textChanged.connect(self._schedule_autosave)
        meta_col.addWidget(self.entry_album)

        self.entry_year = QLineEdit(self.default_year)
        self.entry_year.setPlaceholderText("Année")
        self.entry_year.setMaxLength(4)
        self.entry_year.textChanged.connect(self._on_year_changed)
        meta_col.addWidget(self.entry_year)
        album_row.addLayout(meta_col, 1)
        sidebar.addLayout(album_row)

        cov_btns = QHBoxLayout()
        cov_btns.setSpacing(4)
        self.btn_choose_cover = QPushButton("Fichier")
        self.btn_choose_cover.clicked.connect(self._on_choose_cover_clicked)
        cov_btns.addWidget(self.btn_choose_cover)

        self.btn_web_cover = QPushButton("Web")
        self.btn_web_cover.clicked.connect(self._on_web_cover_clicked)
        cov_btns.addWidget(self.btn_web_cover)

        self.btn_paste_cover = QPushButton("Coller")
        self.btn_paste_cover.clicked.connect(self._on_paste_cover_clicked)
        cov_btns.addWidget(self.btn_paste_cover)

        self.btn_clear_cover = QPushButton("✕")
        self.btn_clear_cover.setMaximumWidth(30)
        self.btn_clear_cover.setEnabled(False)
        self.btn_clear_cover.clicked.connect(lambda: self.update_cover_preview(None))
        cov_btns.addWidget(self.btn_clear_cover)
        sidebar.addLayout(cov_btns)

        sidebar.addWidget(self._make_separator())

        # 4. TRAITEMENT AUDIO
        sidebar.addWidget(self._make_section_label("4. Traitement audio"))

        mast_row = QHBoxLayout()
        self.combo_mastering = QComboBox()
        self.combo_mastering.addItems(MASTERING_PRESETS)
        self.combo_mastering.currentIndexChanged.connect(self._on_mastering_changed)
        mast_row.addWidget(self.combo_mastering, 1)

        btn_mast_help = QPushButton("?")
        btn_mast_help.setMaximumWidth(28)
        btn_mast_help.setToolTip("Comprendre les effets de mastering audio")
        btn_mast_help.clicked.connect(self._show_mastering_help)
        mast_row.addWidget(btn_mast_help)
        sidebar.addLayout(mast_row)

        self.chk_fade = QCheckBox("Fondu doux (0,5 s début/fin)")
        self.chk_fade.setChecked(True)
        self.chk_fade.toggled.connect(self._schedule_autosave)
        sidebar.addWidget(self.chk_fade)

        self.chk_norm = QCheckBox("Normaliser le volume (EBU R128)")
        self.chk_norm.setChecked(False)
        self.chk_norm.toggled.connect(self._on_normalize_toggled)
        sidebar.addWidget(self.chk_norm)

        self.chk_trim_silence = QCheckBox("Supprimer les blancs début/fin")
        self.chk_trim_silence.setChecked(False)
        self.chk_trim_silence.toggled.connect(self._schedule_autosave)
        sidebar.addWidget(self.chk_trim_silence)

        sidebar.addStretch(1)

        # Bouton principal d'analyse
        sidebar.addSpacing(8)
        self.btn_analyze = QPushButton("🔍 Analyser le concert")
        self.btn_analyze.setMinimumHeight(34)
        self.btn_analyze.setStyleSheet("font-weight: bold;")
        self.btn_analyze.clicked.connect(self._on_analyze_clicked)
        sidebar.addWidget(self.btn_analyze)

        # =====================================================================
        # COLONNE DROITE : PISTES, ONDE SONORE & EXPORT
        # =====================================================================
        right_widget = QWidget()
        right_box = QVBoxLayout(right_widget)
        right_box.setContentsMargins(14, 12, 14, 12)
        right_box.setSpacing(8)
        main_layout.addWidget(right_widget, 1)

        # En-tête droite
        top_row = QHBoxLayout()
        top_row.addWidget(self._make_section_label("Pistes détectées & édition"))

        self.btn_wave_zoom = QPushButton("Zoom piste")
        self.btn_wave_zoom.setCheckable(True)
        self.btn_wave_zoom.setEnabled(False)
        self.btn_wave_zoom.setToolTip("Agrandir l'onde sonore autour de la piste sélectionnée (±10s)")
        self.btn_wave_zoom.toggled.connect(self._on_wave_zoom_toggled)
        top_row.addWidget(self.btn_wave_zoom)

        self.lbl_wave_zoom = QLabel("")
        self.lbl_wave_zoom.setVisible(False)
        top_row.addWidget(self.lbl_wave_zoom)

        top_row.addStretch(1)
        self.lbl_summary = QLabel("En attente d'analyse")
        top_row.addWidget(self.lbl_summary)
        right_box.addLayout(top_row)

        # Tableau des pistes
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Exporter", "#", "Nom de la piste (double-clic pour renommer)", "Début", "Fin", "Durée"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_table_context_menu)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.itemChanged.connect(self._on_table_item_changed)

        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(32)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 58)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(1, 38)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(3, 72)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(4, 72)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(5, 72)
        right_box.addWidget(self.table, 1)

        # Barre d'outils édition liste
        tools_row2 = QHBoxLayout()
        tools_row2.addStretch(1)
        self.btn_rename = QPushButton("Renommer")
        self.btn_rename.setEnabled(False)
        self.btn_rename.clicked.connect(self._on_rename_clicked)
        tools_row2.addWidget(self.btn_rename)

        self.btn_paste_list = QPushButton("Coller une tracklist...")
        self.btn_paste_list.setEnabled(False)
        self.btn_paste_list.clicked.connect(self._on_paste_list_clicked)
        tools_row2.addWidget(self.btn_paste_list)

        self.btn_merge = QPushButton("Fusionner")
        self.btn_merge.setEnabled(False)
        self.btn_merge.clicked.connect(self._on_merge_clicked)
        tools_row2.addWidget(self.btn_merge)

        self.btn_clean_short = QPushButton("Nettoyer < 30s")
        self.btn_clean_short.setEnabled(False)
        self.btn_clean_short.clicked.connect(self._on_clean_short_segments)
        tools_row2.addWidget(self.btn_clean_short)

        self.btn_undo = QPushButton("↶ Annuler")
        self.btn_undo.setEnabled(False)
        self.btn_undo.clicked.connect(self._on_undo_clicked)
        tools_row2.addWidget(self.btn_undo)

        self.btn_delete = QPushButton("Supprimer")
        self.btn_delete.setEnabled(False)
        self.btn_delete.clicked.connect(self._on_delete_clicked)
        tools_row2.addWidget(self.btn_delete)
        tools_row2.addStretch(1)
        right_box.addLayout(tools_row2)

        # Onde sonore interactive
        self.waveform = WaveformWidget(self)
        self.waveform.trackSelected.connect(self._select_table_row)
        self.waveform.cursorClicked.connect(lambda _: self.btn_play.setEnabled(True))
        self.waveform.middleClicked.connect(lambda _: self._on_preview_clicked("cursor"))
        self.waveform.splitRequested.connect(self._split_segment_at_time)
        self.waveform.createTrackRequested.connect(self._create_track_in_gap)
        self.waveform.deleteTrackRequested.connect(self._delete_segment_at_index)
        self.waveform.edgeDragStarted.connect(self.save_undo_state)
        self.waveform.edgeDragged.connect(self._on_waveform_edge_dragged)
        self.waveform.edgeDragFinished.connect(self._schedule_autosave)
        self.waveform.zoomChanged.connect(self._on_waveform_zoom_changed)
        right_box.addWidget(self.waveform)

        # Contrôles lecture & calage
        tools_row1 = QHBoxLayout()
        tools_row1.setSpacing(6)
        tools_row1.addStretch(1)

        self.btn_preview_start = QPushButton("▶ Début (8s)")
        self.btn_preview_start.setEnabled(False)
        self.btn_preview_start.clicked.connect(lambda: self._on_preview_clicked("start"))
        tools_row1.addWidget(self.btn_preview_start)

        tools_row1.addWidget(QLabel("Début :"))
        self.btn_start_minus = QPushButton("-1s")
        self.btn_start_minus.setMaximumWidth(40)
        self.btn_start_minus.setEnabled(False)
        self.btn_start_minus.clicked.connect(lambda: self._nudge_time("start", -1.0))
        tools_row1.addWidget(self.btn_start_minus)

        self.btn_start_plus = QPushButton("+1s")
        self.btn_start_plus.setMaximumWidth(40)
        self.btn_start_plus.setEnabled(False)
        self.btn_start_plus.clicked.connect(lambda: self._nudge_time("start", 1.0))
        tools_row1.addWidget(self.btn_start_plus)

        self.btn_prev_track = QPushButton("⏮")
        self.btn_prev_track.setMaximumWidth(36)
        self.btn_prev_track.setEnabled(False)
        self.btn_prev_track.clicked.connect(lambda: self._navigate_track(-1))
        tools_row1.addWidget(self.btn_prev_track)

        self.btn_play = QPushButton("▶")
        self.btn_play.setMaximumWidth(44)
        self.btn_play.setEnabled(False)
        self.btn_play.setToolTip("Lire depuis le curseur (Espace : lecture/stop)")
        self.btn_play.clicked.connect(lambda: self._on_preview_clicked("cursor"))
        tools_row1.addWidget(self.btn_play)

        self.btn_next_track = QPushButton("⏭")
        self.btn_next_track.setMaximumWidth(36)
        self.btn_next_track.setEnabled(False)
        self.btn_next_track.clicked.connect(lambda: self._navigate_track(1))
        tools_row1.addWidget(self.btn_next_track)
        tools_row1.addWidget(QLabel("Fin :"))
        self.btn_end_minus = QPushButton("-1s")
        self.btn_end_minus.setMaximumWidth(40)
        self.btn_end_minus.setEnabled(False)
        self.btn_end_minus.clicked.connect(lambda: self._nudge_time("end", -1.0))
        tools_row1.addWidget(self.btn_end_minus)

        self.btn_end_plus = QPushButton("+1s")
        self.btn_end_plus.setMaximumWidth(40)
        self.btn_end_plus.setEnabled(False)
        self.btn_end_plus.clicked.connect(lambda: self._nudge_time("end", 1.0))
        tools_row1.addWidget(self.btn_end_plus)

        self.btn_preview_end = QPushButton("▶ Fin (5s)")
        self.btn_preview_end.setEnabled(False)
        self.btn_preview_end.clicked.connect(lambda: self._on_preview_clicked("end"))
        tools_row1.addWidget(self.btn_preview_end)

        self.btn_split = QPushButton("✂ Scinder")
        self.btn_split.setEnabled(False)
        self.btn_split.clicked.connect(self._on_split_clicked)
        tools_row1.addWidget(self.btn_split)
        tools_row1.addStretch(1)
        right_box.addLayout(tools_row1)

        shortcuts_hint = QLabel(
            "Espace : Lecture • ←/→ : Curseur • S : Scinder • I/O : Caler • "
            "M : Marqueur • T : Transition • Ctrl+Z : Annuler • Ctrl+? : Aide"
        )
        shortcuts_hint.setToolTip(
            "Espace : Lecture/Stop • ←/→ : Curseur (±1s, +Shift ±0,1s) • "
            "S : Scinder • I/O : Caler début/fin • M : Marqueur (Ctrl+M : Découper) • "
            "T : Transition • Suppr : Supprimer • Ctrl+Z : Annuler • Ctrl+S : Sauver"
        )
        shortcuts_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        shortcuts_hint.setWordWrap(False)
        shortcuts_hint.setStyleSheet("font-size: 10.5px; opacity: 0.7;")
        right_box.addWidget(shortcuts_hint)

        # Statut & barre de progression
        self.lbl_status = QLabel("Prêt")
        right_box.addWidget(self.lbl_status)

        self.progressbar = QProgressBar()
        self.progressbar.setRange(0, 100)
        self.progressbar.setValue(0)
        self.progressbar.setTextVisible(False)
        self.progressbar.setMaximumHeight(10)
        right_box.addWidget(self.progressbar)

        # Barre d'export
        export_row = QHBoxLayout()
        export_row.addWidget(QLabel("Format :"))
        self.combo_fmt = QComboBox()
        self.combo_fmt.addItems(EXPORT_FORMATS)
        self.combo_fmt.currentIndexChanged.connect(self._on_export_format_changed)
        self.combo_fmt.currentIndexChanged.connect(self._schedule_autosave)
        export_row.addWidget(self.combo_fmt)

        export_row.addStretch(1)

        self.btn_open_folder = QPushButton("📂 Ouvrir le dossier")
        self.btn_open_folder.setEnabled(False)
        self.btn_open_folder.clicked.connect(
            lambda: open_folder_native(self.last_output_folder or self.entry_out.text().strip())
        )
        export_row.addWidget(self.btn_open_folder)

        self.btn_extract = QPushButton("Extraire les pistes")
        self.btn_extract.setEnabled(False)
        self.btn_extract.setStyleSheet("font-weight: bold; padding: 6px 16px;")
        self.btn_extract.clicked.connect(self._on_extract_clicked)
        export_row.addWidget(self.btn_extract)
        right_box.addLayout(export_row)
    # =========================================================================
    # RACCOURCIS CLAVIER GLOBAUX
    # =========================================================================
    def _setup_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+?"), self).activated.connect(lambda: ShortcutsDialog(self).exec())
        QShortcut(QKeySequence("Ctrl+Shift+/"), self).activated.connect(lambda: ShortcutsDialog(self).exec())
        QShortcut(QKeySequence("Ctrl+Z"), self).activated.connect(self._on_undo_clicked)
        sc_space = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        sc_space.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_space.activated.connect(self._on_space_shortcut)

    def _on_space_shortcut(self):
        focus = QApplication.focusWidget()
        if isinstance(focus, QLineEdit) or self.table.state() == QAbstractItemView.State.EditingState:
            return
        if self._preview_is_running():
            self.stop_audio_preview()
        elif self.current_target_file:
            self._on_preview_clicked("cursor")

    def keyPressEvent(self, event):
        # Ignorer les raccourcis mono-touche si un champ texte ou éditeur de cellule est actif
        focus = QApplication.focusWidget()
        if isinstance(focus, QLineEdit) or self.table.state() == QAbstractItemView.State.EditingState:
            super().keyPressEvent(event)
            return

        key = event.key()
        mods = event.modifiers()

        if key == Qt.Key.Key_F2:
            rows = self._selected_rows()
            if len(rows) == 1:
                self._on_rename_clicked()
                return

        if key in (Qt.Key.Key_I, Qt.Key.Key_O) and not (
            mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
        ):
            if 0 <= self.selected_track_idx < len(self.detected_segments):
                idx = self.selected_track_idx
                start, end, title, enabled = self.detected_segments[idx]
                pos = self._current_marker_position()
                if pos is not None:
                    if key == Qt.Key.Key_I:
                        prev_end = self.detected_segments[idx - 1][1] if idx > 0 else 0.0
                        if prev_end <= pos <= end - 1.0:
                            self.save_undo_state()
                            self.detected_segments[idx] = (pos, end, title, enabled)
                            self._populate_tree(self.detected_segments, self.total_duration)
                            return
                    else:
                        next_start = (
                            self.detected_segments[idx + 1][0]
                            if idx + 1 < len(self.detected_segments)
                            else self.total_duration
                        )
                        if start + 1.0 <= pos <= next_start:
                            self.save_undo_state()
                            self.detected_segments[idx] = (start, pos, title, enabled)
                            self._populate_tree(self.detected_segments, self.total_duration)
                            return

        if key == Qt.Key.Key_M:
            if mods & Qt.KeyboardModifier.ControlModifier:
                self._split_at_markers()
                return
            if mods & Qt.KeyboardModifier.ShiftModifier:
                self._remove_marker()
                return
            self._add_marker()
            return

        if key == Qt.Key.Key_T:
            if len(self._selected_rows()) == 1:
                self._on_transition_preview_clicked()
                return

        if key == Qt.Key.Key_Space:
            if self._preview_is_running():
                self.stop_audio_preview()
                return
            if self.current_target_file:
                self._on_preview_clicked("cursor")
                return

        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self.total_duration > 0:
            delta = 0.1 if (mods & Qt.KeyboardModifier.ShiftModifier) else 1.0
            if key == Qt.Key.Key_Left:
                delta = -delta
            self._move_wave_cursor(delta)
            return

        if key == Qt.Key.Key_S and not (mods & Qt.KeyboardModifier.ControlModifier):
            if self.waveform.last_click_time is not None:
                for idx, (s, e, _, _) in enumerate(self.detected_segments):
                    if s <= self.waveform.last_click_time <= e:
                        self._split_segment_at_time(idx, self.waveform.last_click_time)
                        return

        if key == Qt.Key.Key_Delete:
            if self._selected_rows():
                self._on_delete_clicked()
                return

        super().keyPressEvent(event)

    def _move_wave_cursor(self, delta: float):
        if self.waveform.last_click_time is None:
            if 0 <= self.selected_track_idx < len(self.detected_segments):
                self.waveform.last_click_time = self.detected_segments[self.selected_track_idx][0]
            else:
                self.waveform.last_click_time = 0.0
        self.waveform.last_click_time = max(
            0.0, min(self.total_duration, self.waveform.last_click_time + delta)
        )
        self.btn_play.setEnabled(True)
        self.waveform.update()

    # =========================================================================
    # UI HELPERS, BARRE DE PROGRESSION & POCHETTE
    # =========================================================================
    def _set_progress(self, frac, status: str | None = None, pulse: bool = False):
        if pulse:
            self.progressbar.setRange(0, 0)
        else:
            self.progressbar.setRange(0, 100)
            if frac is not None:
                self.progressbar.setValue(int(round(max(0.0, min(1.0, float(frac))) * 100)))
        if status is not None:
            self.lbl_status.setText(status)

    def _show_temporary_status(self, message: str):
        prev = self.lbl_status.text()
        self._status_generation += 1
        gen = self._status_generation
        self.lbl_status.setText(message)
        QTimer.singleShot(
            2200,
            lambda: self.lbl_status.setText(prev)
            if (gen == self._status_generation and self.lbl_status.text() == message)
            else None,
        )

    def _set_buttons_enabled(self, enabled: bool):
        has = bool(self.detected_segments)
        if enabled:
            self.btn_analyze.setText("🔍 Analyser le concert")
            self.btn_analyze.setEnabled(True)
        else:
            self.btn_analyze.setText("⏹ Arrêter l'analyse")
            self.btn_analyze.setEnabled(not self.engine.cancel_requested)

        self.btn_choose_cover.setEnabled(enabled)
        self.btn_web_cover.setEnabled(enabled)
        self.btn_paste_cover.setEnabled(enabled)
        self.btn_extract.setEnabled(enabled and has)
        self.btn_clean_short.setEnabled(enabled and has)
        self.btn_paste_list.setEnabled(enabled and has)
        self.btn_undo.setEnabled(enabled and bool(self.undo_stack))
        self.btn_wave_zoom.setEnabled(enabled and self.selected_track_idx >= 0 and bool(self.waveform.peaks))
        self.btn_play.setEnabled(enabled and bool(self.current_target_file) and self.total_duration > 0)
        self._update_track_navigation_buttons(enabled)
        self.btn_open_folder.setEnabled(enabled and bool(self.last_output_folder))
        self.btn_save_project.setEnabled(enabled)
        self.btn_open_project.setEnabled(enabled)

        if not enabled:
            for b in (
                self.btn_rename,
                self.btn_split,
                self.btn_merge,
                self.btn_delete,
                self.btn_clean_short,
                self.btn_preview_start,
                self.btn_preview_end,
                self.btn_play,
                self.btn_prev_track,
                self.btn_next_track,
                self.btn_start_minus,
                self.btn_start_plus,
                self.btn_end_minus,
                self.btn_end_plus,
            ):
                b.setEnabled(False)

    def _show_mastering_help(self):
        QMessageBox.information(
            self,
            "Préréglages de mastering audio",
            "<b>Original</b><br>"
            "Aucun traitement audio, conserve le flux tel quel.<br><br>"
            "<b>Clarté Live</b><br>"
            "Nettoie le grondement grave de salle (90 Hz), atténue le voile sourd "
            "des bas-médiums et met en valeur les voix et instruments.<br><br>"
            "<b>Dynamique Radio</b><br>"
            "Apporte de la rondeur dans les basses, homogénéise le volume et "
            "protège contre la saturation.<br><br>"
            "<b>Immersion Live</b><br>"
            "Combine la clarté vocale et instrumentale avec un élargissement "
            "stéréo doux (+22 %) qui ouvre la scène sans dénaturer le centre.<br><br>"
            "La pré-écoute (<b>Espace / ▶ Lecture</b>) applique l'effet en temps réel.",
        )

    def _on_export_format_changed(self):
        copy_mode = self.combo_fmt.currentText() == DIRECT_COPY_FORMAT
        self.chk_fade.setEnabled(not copy_mode)
        self.chk_norm.setEnabled(not copy_mode)
        self.chk_trim_silence.setEnabled(not copy_mode)

    def _on_mastering_changed(self):
        self._schedule_autosave()
        self._restart_continuous_preview_if_running()

    def _on_normalize_toggled(self):
        self._schedule_autosave()
        self._restart_continuous_preview_if_running()

    def _on_year_changed(self):
        if not self._setting_year_programmatically:
            self._year_manually_modified = True
        self._schedule_autosave()

    def _on_browse_input(self):
        filepath, _ = QFileDialog.getOpenFileName(self, "Choisir un fichier source")
        if filepath:
            self.entry_file.setText(filepath)

    def _on_browse_output(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Choisir le dossier de sortie", self.entry_out.text().strip()
        )
        if folder:
            self.entry_out.setText(folder)

    def update_cover_preview(self, image_path: str | None, reset_crop: bool = True):
        if image_path and os.path.isfile(image_path):
            img = QImage(image_path)
            if not img.isNull():
                self.cover_area.set_image(img, reset_crop=reset_crop)
                self.current_cover_path = image_path
                self.btn_clear_cover.setEnabled(True)
                self._schedule_autosave()
                return
            self._set_progress(None, "Pochette invalide ou illisible", False)

        self.cover_area.set_image(None, reset_crop=reset_crop)
        self.current_cover_path = None
        self.btn_clear_cover.setEnabled(False)
        self._schedule_autosave()

    def _on_choose_cover_clicked(self):
        filepath, _ = QFileDialog.getOpenFileName(
            self, "Choisir une pochette", "", "Images (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        if filepath:
            self.update_cover_preview(filepath, reset_crop=True)

    def _on_paste_cover_clicked(self):
        clipboard = QApplication.clipboard()
        img = clipboard.image()
        if img.isNull():
            img = clipboard.pixmap().toImage()
        img = img.convertToFormat(QImage.Format.Format_RGBA8888)
        if not img.isNull():
            dest = os.path.join(self.temp_dir, "clipboard_cover.png")
            img.save(dest, "PNG")
            self.update_cover_preview(dest, reset_crop=True)
        else:
            QMessageBox.warning(
                self,
                "Presse-papiers vide",
                "Aucune image trouvée dans le presse-papiers.\n"
                "Faites 'Clic droit > Copier l'image' dans votre navigateur puis réessayez.",
            )

    def _on_web_cover_clicked(self):
        artist = self.entry_artist.text().strip()
        album = self.entry_album.text().strip()
        query = f"{artist} {album}".strip()
        if not query and self.current_target_file:
            query = os.path.splitext(os.path.basename(self.current_target_file))[0]

        dlg = WebCoverDialog(
            self,
            query,
            self.temp_dir,
            self.web_cover_candidates,
            self.current_cover_path,
            self.cover_area.get_crop_state(),
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.applied_cover_path:
            self.cover_area.set_crop_state(*dlg.applied_crop)
            self.update_cover_preview(dlg.applied_cover_path, reset_crop=False)

    # =========================================================================
    # TABLEAU DES PISTES & SYNCHRONISATION ONDE SONORE
    # =========================================================================
    def _on_wave_zoom_toggled(self, checked: bool):
        if checked:
            if self.waveform.wave_zoom > 1.0 or not (0 <= self.selected_track_idx < len(self.detected_segments)):
                self.btn_wave_zoom.setChecked(False)
                return
            self.waveform.zoom_to_track(self.selected_track_idx)
        else:
            self.waveform.reset_view()

    def _on_waveform_zoom_changed(self, zoom: float):
        if zoom > 1.0:
            self.lbl_wave_zoom.setText(f"Zoom {zoom:.1f}x")
            self.lbl_wave_zoom.setVisible(True)
        else:
            self.lbl_wave_zoom.setVisible(False)
            if self.btn_wave_zoom.isChecked():
                self.btn_wave_zoom.blockSignals(True)
                self.btn_wave_zoom.setChecked(False)
                self.btn_wave_zoom.blockSignals(False)

    def _on_waveform_edge_dragged(self, idx: int, start: float, end: float):
        if not (0 <= idx < len(self.detected_segments)):
            return
        _, _, title, enabled = self.detected_segments[idx]
        self.detected_segments[idx] = (start, end, title, enabled)
        self._updating_table = True
        try:
            self.table.item(idx, 3).setText(ConcertEngine.format_time(start))
            self.table.item(idx, 4).setText(ConcertEngine.format_time(end))
            self.table.item(idx, 5).setText(ConcertEngine.format_time(end - start))
        finally:
            self._updating_table = False

    def _select_table_row(self, idx: int):
        if 0 <= idx < self.table.rowCount():
            self.table.selectRow(idx)
            self.table.scrollToItem(self.table.item(idx, 2))

    def _update_summary_label(self, segs=None, total_dur=None):
        segs = self.detected_segments if segs is None else segs
        total_dur = self.total_duration if total_dur is None else total_dur
        if segs:
            self.lbl_summary.setText(
                f"<span style='color:#2e7d32;'><b>{len(segs)} pistes</b> • Total : {ConcertEngine.format_time(total_dur)}</span>"
            )
        else:
            self.lbl_summary.setText("<span style='color:#c62828;'>Aucune piste détectée</span>")

    def _populate_tree(self, segs: list, total_dur: float):
        self._updating_table = True
        try:
            self.table.setRowCount(0)
            for i, (s, e, t, enabled) in enumerate(segs):
                self.table.insertRow(i)

                chk_item = QTableWidgetItem()
                chk_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                chk_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                chk_item.setCheckState(Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked)
                self.table.setItem(i, 0, chk_item)

                num_item = QTableWidgetItem(f"{i + 1:02d}")
                num_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                num_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.table.setItem(i, 1, num_item)

                title_item = QTableWidgetItem(t)
                title_item.setFlags(Qt.ItemFlag.ItemIsEditable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.table.setItem(i, 2, title_item)

                start_item = QTableWidgetItem(ConcertEngine.format_time(s))
                start_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                start_item.setFlags(Qt.ItemFlag.ItemIsEditable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.table.setItem(i, 3, start_item)

                end_item = QTableWidgetItem(ConcertEngine.format_time(e))
                end_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                end_item.setFlags(Qt.ItemFlag.ItemIsEditable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.table.setItem(i, 4, end_item)

                dur_item = QTableWidgetItem(ConcertEngine.format_time(e - s))
                dur_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                dur_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.table.setItem(i, 5, dur_item)
        finally:
            self._updating_table = False

        self._update_summary_label(segs, total_dur)
        self.waveform.segments = list(segs)
        self.waveform.markers = list(self.markers)
        self.waveform.total_duration = total_dur
        self.waveform.selected_track_idx = self.selected_track_idx
        self.waveform.update()

        if self.detected_segments:
            self._schedule_autosave()
        elif not self._autosave_suspended and self.current_target_file:
            self._clear_autosave_file()

    def _on_table_item_changed(self, item: QTableWidgetItem):
        if self._updating_table:
            return
        idx = item.row()
        col = item.column()
        if not (0 <= idx < len(self.detected_segments)):
            return

        start, end, title, enabled = self.detected_segments[idx]

        if col == 0:
            new_enabled = item.checkState() == Qt.CheckState.Checked
            if new_enabled != enabled:
                self.save_undo_state()
                self.detected_segments[idx] = (start, end, title, new_enabled)
                self._schedule_autosave()
            return

        new_text = item.text().strip()
        if col == 2:
            if new_text and new_text != title:
                self.save_undo_state()
                self.detected_segments[idx] = (start, end, new_text, enabled)
                self._schedule_autosave()
            elif not new_text:
                self._populate_tree(self.detected_segments, self.total_duration)
            return

        if col in (3, 4):
            try:
                val = float(ConcertEngine.parse_time(new_text))
            except ValueError as err:
                QMessageBox.critical(self, "Erreur", str(err))
                self._populate_tree(self.detected_segments, self.total_duration)
                return

            max_dur = self.total_duration if self.total_duration > 0 else end + 3600.0
            if col == 3:
                if val < 0 or val >= end - 1.0:
                    QMessageBox.critical(self, "Erreur", "Le début doit être inférieur à la fin de la piste.")
                    self._populate_tree(self.detected_segments, self.total_duration)
                    return
                start = val
            else:
                if val <= start + 1.0 or val > max_dur:
                    QMessageBox.critical(
                        self,
                        "Erreur",
                        f"La fin doit être comprise entre le début et {ConcertEngine.format_time(max_dur)}.",
                    )
                    self._populate_tree(self.detected_segments, self.total_duration)
                    return
                end = val

            self.save_undo_state()
            self.detected_segments[idx] = (start, end, title, enabled)
            self._populate_tree(self.detected_segments, self.total_duration)

    def _on_table_context_menu(self, pos):
        item = self.table.itemAt(pos)
        if item is None:
            return
        row = item.row()
        if row not in self._selected_rows():
            self.table.selectRow(row)

        menu = QMenu(self)
        act_trim = menu.addAction("✂ Rogner intros / applaudissements")
        act_trim.triggered.connect(self._trim_selected_segments)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _selected_rows(self) -> list[int]:
        return sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})

    def _on_selection_changed(self):
        rows = self._selected_rows()
        c = len(rows)
        self.btn_rename.setEnabled(c == 1)
        self.btn_split.setEnabled(c == 1)
        self.btn_preview_start.setEnabled(c == 1)
        self.btn_preview_end.setEnabled(c == 1)
        self.btn_start_minus.setEnabled(c == 1)
        self.btn_start_plus.setEnabled(c == 1)
        self.btn_end_minus.setEnabled(c == 1)
        self.btn_end_plus.setEnabled(c == 1)
        self.btn_delete.setEnabled(c >= 1)

        contig = c >= 2 and all(rows[i] + 1 == rows[i + 1] for i in range(c - 1))
        self.btn_merge.setEnabled(contig)

        self.selected_track_idx = rows[0] if c == 1 else -1
        self.waveform.selected_track_idx = self.selected_track_idx
        self._update_track_navigation_buttons()

        self.btn_wave_zoom.setEnabled(c == 1 and bool(self.waveform.peaks))
        if c != 1 and self.btn_wave_zoom.isChecked():
            self.btn_wave_zoom.setChecked(False)
        elif c == 1 and self.btn_wave_zoom.isChecked():
            self.waveform.zoom_to_track(self.selected_track_idx)
        self.waveform.update()

    def _update_track_navigation_buttons(self, enabled: bool = True):
        idx = self.selected_track_idx
        has_sel = 0 <= idx < len(self.detected_segments)
        self.btn_prev_track.setEnabled(enabled and has_sel and idx > 0)
        self.btn_next_track.setEnabled(enabled and has_sel and idx < len(self.detected_segments) - 1)

    def _navigate_track(self, offset: int):
        rows = self._selected_rows()
        if len(rows) != 1:
            return
        target = rows[0] + offset
        if not (0 <= target < len(self.detected_segments)):
            return
        was_playing = self._preview_is_running()
        if was_playing:
            self.stop_audio_preview(reset_controls=False)
        self.table.selectRow(target)
        self.waveform.last_click_time = self.detected_segments[target][0]
        self.waveform.update()
        if was_playing:
            self._on_preview_clicked("cursor")

    # =========================================================================
    # ÉDITION, SCISSION, FUSION, MARQUEURS & ROGNAGE
    # =========================================================================
    def save_undo_state(self):
        self.undo_stack.append((list(self.detected_segments), list(self.markers), self._last_added_marker))
        if len(self.undo_stack) > 30:
            self.undo_stack.pop(0)
        self.btn_undo.setEnabled(True)

    def _on_undo_clicked(self):
        if not self.undo_stack:
            return
        prev_segs, prev_markers, prev_last = self.undo_stack.pop()
        self.detected_segments = prev_segs
        self.markers = prev_markers
        self._last_added_marker = prev_last
        self.selected_track_idx = -1
        self._populate_tree(self.detected_segments, self.total_duration)
        self._set_buttons_enabled(True)

    def _renumber_segments(self, segs: list) -> list:
        out = []
        for i, (s, e, t, enabled) in enumerate(segs, 1):
            if re.match(r"^Piste \d+$", t):
                t = f"Piste {i:02d}"
            elif re.match(r"^\d+\s*-\s*", t):
                t = re.sub(r"^\d+\s*-\s*", f"{i:02d} - ", t)
            out.append((s, e, t, enabled))
        return out

    def _nudge_time(self, edge: str, delta: float):
        rows = self._selected_rows()
        if len(rows) != 1:
            return
        idx = rows[0]
        self.save_undo_state()
        start, end, title, enabled = self.detected_segments[idx]
        if edge == "start":
            new_start = max(0.0, min(end - 2.0, start + delta))
            self.detected_segments[idx] = (new_start, end, title, enabled)
        else:
            max_end = self.total_duration if self.total_duration > 0 else end + 60.0
            new_end = max(start + 2.0, min(max_end, end + delta))
            self.detected_segments[idx] = (start, new_end, title, enabled)
        self._populate_tree(self.detected_segments, self.total_duration)
        self.table.selectRow(idx)

    def _on_rename_clicked(self):
        rows = self._selected_rows()
        if len(rows) == 1:
            item = self.table.item(rows[0], 2)
            if item:
                self.table.editItem(item)

    def _on_merge_clicked(self):
        rows = self._selected_rows()
        if len(rows) < 2:
            return
        self.save_undo_state()
        f, l = rows[0], rows[-1]
        merged = (
            self.detected_segments[f][0],
            self.detected_segments[l][1],
            self.detected_segments[f][2],
            all(seg[3] for seg in self.detected_segments[f : l + 1]),
        )
        self.detected_segments = self._renumber_segments(
            self.detected_segments[:f] + [merged] + self.detected_segments[l + 1 :]
        )
        self._populate_tree(self.detected_segments, self.total_duration)
        self._set_buttons_enabled(True)

    def _on_clean_short_segments(self):
        if not self.detected_segments:
            return
        short_indices = [
            idx for idx, (s, e, _, _) in enumerate(self.detected_segments) if e - s < 30.0
        ]
        if not short_indices:
            self._set_progress(1.0, "Aucune piste de moins de 30 secondes à nettoyer.", False)
            return
        if len(short_indices) == len(self.detected_segments):
            short_indices.remove(0)
            if not short_indices:
                self._set_progress(1.0, "Une seule piste conservée ; aucune piste supprimée.", False)
                return
        removed_count = len(short_indices)
        self.save_undo_state()
        removed_set = set(short_indices)
        self.detected_segments = self._renumber_segments(
            [seg for idx, seg in enumerate(self.detected_segments) if idx not in removed_set]
        )
        self._populate_tree(self.detected_segments, self.total_duration)
        self._set_buttons_enabled(True)
        self._set_progress(
            1.0,
            f"Nettoyage terminé : {removed_count} piste(s) de moins de 30 secondes supprimée(s).",
            False,
        )

    def _on_delete_clicked(self):
        rows = self._selected_rows()
        if not rows:
            return
        self.save_undo_state()
        for idx in sorted(rows, reverse=True):
            del self.detected_segments[idx]
        self.detected_segments = self._renumber_segments(self.detected_segments)
        self.selected_track_idx = -1
        self._populate_tree(self.detected_segments, self.total_duration)
        self._set_buttons_enabled(True)

    def _delete_segment_at_index(self, idx: int):
        if 0 <= idx < len(self.detected_segments):
            self.save_undo_state()
            del self.detected_segments[idx]
            self.detected_segments = self._renumber_segments(self.detected_segments)
            self.selected_track_idx = -1
            self._populate_tree(self.detected_segments, self.total_duration)
            self._set_buttons_enabled(True)

    def _create_track_in_gap(self, gap_start: float, gap_end: float, insert_pos: int):
        self.save_undo_state()
        new_seg = (gap_start, gap_end, f"Piste {insert_pos + 1:02d}", True)
        new_list = self.detected_segments[:insert_pos] + [new_seg] + self.detected_segments[insert_pos:]
        self.detected_segments = self._renumber_segments(new_list)
        self.selected_track_idx = insert_pos
        self._populate_tree(self.detected_segments, self.total_duration)
        self._set_buttons_enabled(True)

    def _split_segment_at_time(self, idx: int, cut_time: float) -> bool:
        if not (0 <= idx < len(self.detected_segments)):
            return False
        start, end, title, enabled = self.detected_segments[idx]
        if not (start + 0.5 < cut_time < end - 0.5):
            return False

        self.save_undo_state()
        clean_base = re.sub(r"^\d+\s*-\s*", "", title).strip()
        clean_base = re.sub(r"(?:\s*\(Partie\s*\d+\))+", "", clean_base).strip()
        if re.match(r"^Piste\s*\d+$", clean_base, re.IGNORECASE):
            part1 = (start, cut_time, f"Piste {idx + 1:02d}", enabled)
            part2 = (cut_time, end, f"Piste {idx + 2:02d}", enabled)
        else:
            part1 = (start, cut_time, f"{idx + 1:02d} - {clean_base} (Partie 1)", enabled)
            part2 = (cut_time, end, f"{idx + 2:02d} - {clean_base} (Partie 2)", enabled)
        new_list = self.detected_segments[:idx] + [part1, part2] + self.detected_segments[idx + 1 :]
        self.detected_segments = self._renumber_segments(new_list)
        self.selected_track_idx = idx
        self._populate_tree(self.detected_segments, self.total_duration)
        self._set_buttons_enabled(True)
        return True

    def _on_split_clicked(self):
        rows = self._selected_rows()
        if len(rows) != 1:
            return
        idx = rows[0]
        start, end, title, _ = self.detected_segments[idx]
        if (end - start) < 6.0:
            QMessageBox.warning(self, "Attention", "Cette piste est trop courte pour être scindée.")
            return
        if self.waveform.last_click_time is not None and start + 1.0 < self.waveform.last_click_time < end - 1.0:
            mid_default = self.waveform.last_click_time
        else:
            mid_default = (start + end) / 2.0

        def play_snippet(p_start: float, dur: float):
            if not self.current_target_file:
                return
            self.stop_audio_preview(reset_controls=False)
            gen = self._begin_audio_preview("split")
            af = self._get_preview_af_filter()
            self._start_preview_worker(p_start, dur, gen, continuous=False, preview_filter=af)

        dlg = SplitTrackDialog(self, title, start, end, mid_default, play_snippet, self.stop_audio_preview)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.chosen_cut_sec is not None:
            self._split_segment_at_time(idx, dlg.chosen_cut_sec)

    def _on_paste_list_clicked(self):
        if not self.detected_segments:
            return
        dlg = TracklistDialog(
            self,
            len(self.detected_segments),
            self.entry_artist.text().strip(),
            self.entry_album.text().strip(),
            self.entry_year.text().strip(),
            self._apply_pasted_tracklist,
        )
        dlg.exec()

    def _apply_pasted_tracklist(self, raw: str) -> bool:
        track_number_pattern = re.compile(r"^\s*\d{1,3}\s*[.):\-–—]\s+")
        leading_ts = re.compile(r"^\s*[\(\[]?(\d{1,2}:\d{2}(?::\d{2})?)[\)\]]?(?:\s*[-–—:|]\s*|\s+)(.+)$")
        trailing_ts = re.compile(r"^(.+?)(?:\s*[-–—:|(\[]+\s*|\s+)(\d{1,2}:\d{2}(?::\d{2})?)[\)\]]?\s*$")

        entries = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            line = track_number_pattern.sub("", line, count=1)
            timestamp = None
            title_source = line
            m = leading_ts.match(line)
            if m:
                timestamp = ConcertEngine.parse_tracklist_timestamp(m.group(1))
                if timestamp is not None:
                    title_source = m.group(2)
            if timestamp is None:
                m = trailing_ts.match(line)
                if m:
                    timestamp = ConcertEngine.parse_tracklist_timestamp(m.group(2))
                    if timestamp is not None:
                        title_source = m.group(1)
            title = ConcertEngine.clean_tracklist_title(title_source)
            if title:
                entries.append((timestamp, title))

        timed = [(st, ti) for st, ti in entries if st is not None]
        increasing = all(cur[0] > prev[0] for prev, cur in zip(timed, timed[1:]))
        rebuild = len(timed) >= 2 and increasing

        updated = list(self.detected_segments)
        if rebuild:
            if self.total_duration <= 0 or not self.current_target_file:
                QMessageBox.warning(
                    self,
                    "Analyse requise",
                    "Analysez d'abord la vidéo ou le fichier audio avant d'appliquer une tracklist minutée.",
                )
                return False
            timed = [(st, ti) for st, ti in timed if 0 <= st < self.total_duration - 0.5]
            updated = []
            if timed and timed[0][0] > 5.0:
                updated.append((0.0, timed[0][0], "Intro", True))
            for idx, (st, ti) in enumerate(timed):
                end = timed[idx + 1][0] if idx + 1 < len(timed) else self.total_duration
                end = min(end, self.total_duration)
                if end > st:
                    updated.append((st, end, ti, True))
            if not updated:
                self._set_progress(1.0, "Aucun minutage de la tracklist ne correspond à la durée du fichier.", False)
                return True
        else:
            titles = [ti for _, ti in entries]
            for idx in range(min(len(titles), len(updated))):
                s, e, _, en = updated[idx]
                updated[idx] = (s, e, f"{idx + 1:02d} - {titles[idx]}", en)

        if rebuild or updated != self.detected_segments:
            self.save_undo_state()
            self.detected_segments = updated
            self.selected_track_idx = -1
            if rebuild:
                self.btn_wave_zoom.setChecked(False)
                self.waveform.reset_view()
            self._populate_tree(self.detected_segments, self.total_duration)
            self._set_buttons_enabled(True)
        return True

    # =========================================================================
    # MARQUEURS & ROGNAGE AUTOMATIQUE DES INTROS / APPLAUDISSEMENTS
    # =========================================================================
    def _current_marker_position(self) -> float | None:
        if (
            self._preview_is_running()
            and self.active_preview_mode == "cursor"
            and self.waveform.playback_position is not None
        ):
            return self.waveform.playback_position
        return self.waveform.last_click_time

    def _add_marker(self):
        pos = self._current_marker_position()
        if pos is None or self.total_duration <= 0:
            return
        pos = max(0.0, min(self.total_duration, pos))
        nearby = next((m for m in self.markers if abs(m - pos) <= 0.2), None)
        if nearby is None:
            self.markers = ConcertEngine.normalize_markers([*self.markers, pos])
            nearby = min(self.markers, key=lambda m: abs(m - pos))
        self._last_added_marker = nearby
        self.waveform.markers = list(self.markers)
        self.waveform.update()
        self._schedule_autosave()
        sec = int(round(pos))
        cnt = len(self.markers)
        self._show_temporary_status(
            f"Marqueur ajouté à {sec // 60:02d}:{sec % 60:02d} — {cnt} marqueur{'s' if cnt != 1 else ''}"
        )

    def _remove_marker(self):
        if not self.markers:
            return
        pos = self._current_marker_position()
        closest = min(self.markers, key=lambda m: abs(m - pos)) if pos is not None else None
        if closest is not None and abs(closest - pos) < 3.0:
            to_rem = closest
        elif self._last_added_marker in self.markers:
            to_rem = self._last_added_marker
        else:
            to_rem = self.markers[-1]
        self.markers.remove(to_rem)
        if self._last_added_marker == to_rem:
            self._last_added_marker = self.markers[-1] if self.markers else None
        self.waveform.markers = list(self.markers)
        self.waveform.update()
        self._schedule_autosave()

    def _split_at_markers(self):
        if not self.markers or self.total_duration <= 0:
            return
        markers = ConcertEngine.normalize_markers(self.markers, self.total_duration)
        if self.detected_segments:
            split_segs = []
            for start, end, title, enabled in self.detected_segments:
                cuts = [m for m in markers if start < m < end]
                if not cuts:
                    split_segs.append((start, end, title, enabled))
                    continue
                clean_t = re.sub(r"^\d+\s*-\s*", "", title).strip()
                clean_t = re.sub(r"(?:\s*\(Partie\s*\d+\))+", "", clean_t).strip()
                bounds = [start, *cuts, end]
                for p_idx, (ps, pe) in enumerate(zip(bounds, bounds[1:]), 1):
                    if re.match(r"^Piste\s*\d+$", clean_t, re.IGNORECASE):
                        pt = f"Piste {len(split_segs) + 1:02d}"
                    else:
                        pt = f"{len(split_segs) + 1:02d} - {clean_t} (Partie {p_idx})"
                    split_segs.append((ps, pe, pt, enabled))
            updated = self._renumber_segments(split_segs)
        else:
            cuts = [m for m in markers if 0.0 < m < self.total_duration]
            bounds = [0.0, *cuts, self.total_duration]
            updated = [
                (s, e, f"Piste {i:02d}", True)
                for i, (s, e) in enumerate(zip(bounds, bounds[1:]), 1)
                if e > s
            ]

        self.save_undo_state()
        self.detected_segments = updated
        self.markers = []
        self._last_added_marker = None
        self.selected_track_idx = -1
        self._populate_tree(self.detected_segments, self.total_duration)
        self._set_buttons_enabled(True)

    @staticmethod
    def _median_amplitude(values: list[float]) -> float:
        ordered = sorted(values)
        mid = len(ordered) // 2
        if len(ordered) % 2:
            return ordered[mid]
        return (ordered[mid - 1] + ordered[mid]) / 2.0

    def _detect_waveform_transition(self, start: float, end: float, from_start: bool, max_offset: float) -> float | None:
        if not self.waveform.peaks or self.total_duration <= 0:
            return None
        sample_count = len(self.waveform.peaks)
        sec_per_sample = self.total_duration / sample_count
        if sec_per_sample > 1.0:
            return None
        s_idx = max(0, int(start / self.total_duration * sample_count))
        e_idx = min(sample_count, int(end / self.total_duration * sample_count) + 1)
        amps = [abs(float(self.waveform.peaks[i])) for i in range(s_idx, e_idx)]
        if from_start:
            amps = amps[: int(45.0 / sec_per_sample) + 1]
        else:
            amps = list(reversed(amps))[: int(45.0 / sec_per_sample) + 1]
        if not amps:
            return None

        win = max(1, int(round(2.0 / sec_per_sample)))
        step = max(1, int(round(0.5 / sec_per_sample)))
        last_cand = min(len(amps) - 2 * win, int(max_offset / sec_per_sample))
        for cand in range(win, last_cand + 1, step):
            before = self._median_amplitude(amps[cand - win : cand])
            after = self._median_amplitude(amps[cand : cand + win])
            conf = self._median_amplitude(amps[cand + win : cand + 2 * win])
            contrast = abs(after - before)
            if (
                contrast >= 0.08
                and max(before, after) / max(min(before, after), 0.01) >= 1.8
                and abs(conf - before) >= contrast * 0.5
                and abs(conf - after) <= contrast * 0.75
            ):
                fine_win = max(1, int(round(0.5 / sec_per_sample)))
                f_start = max(1, cand - step)
                f_end = min(len(amps) - fine_win, cand + 2 * step, int(max_offset / sec_per_sample))
                best_cand = cand
                best_contrast = 0.0
                for b in range(f_start, f_end + 1):
                    fb = self._median_amplitude(amps[b - fine_win : b])
                    fa = self._median_amplitude(amps[b : b + fine_win])
                    fc = abs(fa - fb)
                    if fc >= 0.08 and max(fb, fa) / max(min(fb, fa), 0.01) >= 1.8 and fc > best_contrast:
                        best_cand = b
                        best_contrast = fc
                return min(max_offset, (best_cand + fine_win / 2.0) * sec_per_sample)
        return None

    def _trim_selected_segments(self):
        indices = self._selected_rows()
        if not indices:
            return
        min_dur = 2.0
        resp = 0.3
        updates = {}
        trimmed_edges = 0
        for idx in indices:
            start, end, title, enabled = self.detected_segments[idx]
            dur = end - start
            if dur < 10.0 or not self.waveform.peaks:
                continue
            s_off = self._detect_waveform_transition(start, end, True, min(45.0, dur - min_dur + resp))
            new_s = start + max(0.0, s_off - resp) if s_off is not None else start
            rem = end - new_s
            e_off = self._detect_waveform_transition(new_s, end, False, min(45.0, rem - min_dur + resp))
            new_e = end - max(0.0, e_off - resp) if e_off is not None else end
            if new_e - new_s < min_dur:
                continue
            if new_s != start or new_e != end:
                updates[idx] = (new_s, new_e, title, enabled)
                trimmed_edges += int(new_s != start) + int(new_e != end)

        if updates:
            self.save_undo_state()
            for idx, seg in updates.items():
                self.detected_segments[idx] = seg
            self._populate_tree(self.detected_segments, self.total_duration)
            self._show_temporary_status(
                f"Rognage terminé : {len(updates)} piste(s), {trimmed_edges} bord(s) ajusté(s)."
            )
        else:
            self._show_temporary_status("Aucune transition nette détectée ; pistes inchangées.")

    # =========================================================================
    # PRÉ-ÉCOUTE AUDIO & CURSEUR ANIMÉ
    # =========================================================================
    def _get_preview_af_filter(self) -> str:
        preset = self.combo_mastering.currentText()
        filters = []
        m_filter = MASTERING_PRESET_FILTERS.get(preset)
        if m_filter:
            filters.append(m_filter)
        if self.chk_norm.isChecked():
            filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
        return ",".join(filters)

    def _restart_continuous_preview_if_running(self):
        if self.active_preview_mode == "cursor" and self._preview_is_running():
            self.stop_audio_preview(reset_controls=False)
            self._on_preview_clicked("cursor")

    def _preview_is_running(self) -> bool:
        with self.preview_lock:
            return self.preview_process is not None and self.preview_process.poll() is None

    def _begin_audio_preview(self, mode: str) -> int:
        with self.preview_lock:
            self.preview_generation += 1
            self.active_preview_mode = mode
            return self.preview_generation

    def stop_audio_preview(self, generation: int | None = None, reset_controls: bool = True) -> int:
        with self.preview_lock:
            if generation is not None and generation != self.preview_generation:
                return self.preview_generation
            self.preview_generation += 1
            current_gen = self.preview_generation
            if (
                self.active_preview_mode == "cursor"
                and self.playback_started_at is not None
                and self.playback_start_position is not None
                and self.playback_end_position is not None
            ):
                stopped_pos = min(
                    self.playback_end_position,
                    self.playback_start_position + max(0.0, time.monotonic() - self.playback_started_at),
                )
            else:
                stopped_pos = None
            self.active_preview_mode = None
            self.playback_started_at = None
            self.playback_start_position = None
            self.playback_end_position = None
            proc = self.preview_process
            self.preview_process = None

        if stopped_pos is not None:
            self.waveform.last_click_time = stopped_pos
        terminate_process_group(proc)

        if threading.current_thread() is threading.main_thread():
            self._finish_preview_ui(reset_controls)
        else:
            self._previewFinished.emit(reset_controls)
        return current_gen

    def _finish_preview_ui(self, reset_controls: bool):
        self.playback_timer.stop()
        self.waveform.playback_position = None
        self.waveform.update()
        if reset_controls:
            self.btn_preview_start.setText("▶ Début (8s)")
            self.btn_preview_end.setText("▶ Fin (5s)")
            self.btn_play.setText("▶")

    def _on_preview_clicked(self, mode: str):
        if not self.current_target_file:
            return
        running = self._preview_is_running()
        if running and self.active_preview_mode == mode:
            self.stop_audio_preview()
            return

        if mode == "cursor":
            play_start = self.waveform.last_click_time if self.waveform.last_click_time is not None else 0.0
            play_end = self.total_duration
        else:
            rows = self._selected_rows()
            if len(rows) != 1:
                if running:
                    self.stop_audio_preview()
                return
            start, end, _, _ = self.detected_segments[rows[0]]
            if mode == "start":
                play_start = start
                play_end = min(end, start + 8.0)
            else:
                play_start = max(start, end - 5.0)
                play_end = end

        if play_end <= play_start:
            if running:
                self.stop_audio_preview()
            return

        self.stop_audio_preview(reset_controls=False)
        duration = play_end - play_start
        gen = self._begin_audio_preview(mode)
        if mode == "cursor":
            self.btn_play.setText("■")
        elif mode == "start":
            self.btn_preview_start.setText("■")
        else:
            self.btn_preview_end.setText("■")

        af = self._get_preview_af_filter()
        self._start_preview_worker(play_start, duration, gen, continuous=(mode == "cursor"), preview_filter=af)

    def _on_transition_preview_clicked(self):
        if not self.current_target_file:
            return
        rows = self._selected_rows()
        if len(rows) != 1:
            return
        idx = rows[0]
        start, end, _, _ = self.detected_segments[idx]
        seg_dur = max(0.0, end - start)
        if idx + 1 < len(self.detected_segments):
            ns, ne, _, _ = self.detected_segments[idx + 1]
            nd = max(0.0, ne - ns)
            segs = [(max(start, end - 4.0), min(4.0, seg_dur)), (ns, min(4.0, nd))]
        else:
            segs = [(max(start, end - 5.0), min(5.0, seg_dur))]
        segs = [(s, d) for s, d in segs if d > 0]
        if not segs:
            return

        self.stop_audio_preview(reset_controls=False)
        gen = self._begin_audio_preview("transition")
        af = self._get_preview_af_filter()
        threading.Thread(
            target=self._run_transition_thread,
            args=(segs, gen, af),
            daemon=True,
        ).start()

    def _run_transition_thread(self, segs: list, gen: int, af: str):
        try:
            ffm, _ = self.engine.ensure_ffmpeg()
            ffplay = self.engine.get_ffplay_executable(ffm)
            if not ffplay:
                raise RuntimeError("ffplay est introuvable pour la pré-écoute audio.")
            for start, duration in segs:
                with self.preview_lock:
                    if gen != self.preview_generation:
                        return
                cmd = [ffplay, "-nodisp", "-autoexit", "-loglevel", "error", "-ss", str(start), "-t", str(duration)]
                if af:
                    cmd.extend(["-af", af])
                cmd.append(self.current_target_file)
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **popen_kwargs())
                with self.preview_lock:
                    self.preview_process = proc
                proc.wait()
        except Exception as err:
            with self.preview_lock:
                is_cur = gen == self.preview_generation
            if is_cur:
                self._errorOccurred.emit("Erreur de pré-écoute", str(err))
        finally:
            self.stop_audio_preview(gen)

    def _start_preview_worker(self, start: float, duration: float, gen: int, continuous: bool, preview_filter: str):
        threading.Thread(
            target=self._run_preview_thread,
            args=(start, duration, gen, continuous, preview_filter),
            daemon=True,
        ).start()

    def _run_preview_thread(self, start: float, duration: float, gen: int, continuous: bool, preview_filter: str):
        try:
            ffm, _ = self.engine.ensure_ffmpeg()
            ffplay = self.engine.get_ffplay_executable(ffm)
            if not ffplay:
                raise RuntimeError("ffplay est introuvable pour la pré-écoute audio.")

            cmd = [ffplay, "-nodisp", "-autoexit", "-loglevel", "error", "-ss", str(start), "-t", str(duration)]
            if preview_filter:
                cmd.extend(["-af", preview_filter])
            cmd.append(self.current_target_file)

            with self.preview_lock:
                if gen != self.preview_generation:
                    return
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **popen_kwargs())
                self.preview_process = proc
                t0 = time.monotonic()
                self.playback_started_at = t0
                self.playback_start_position = start
                self.playback_end_position = start + duration

            self._previewStarted.emit(start, duration, gen, continuous)
            proc.wait()
        except Exception as err:
            with self.preview_lock:
                is_cur = gen == self.preview_generation
            if is_cur:
                self._errorOccurred.emit("Erreur de pré-écoute", str(err))
        finally:
            self.stop_audio_preview(gen)

    def _on_preview_started_ui(self, start: float, duration: float, gen: int, continuous: bool):
        with self.preview_lock:
            if gen != self.preview_generation:
                return
        self.waveform.playback_position = start
        if continuous:
            self.waveform.last_click_time = start
        self.waveform.update()
        self.playback_timer.start()

    def _on_playback_tick(self):
        with self.preview_lock:
            proc = self.preview_process
            t0 = self.playback_started_at
            start = self.playback_start_position
            end = self.playback_end_position
            mode = self.active_preview_mode

        if proc is None or proc.poll() is not None or t0 is None or start is None or end is None:
            self.playback_timer.stop()
            self.waveform.playback_position = None
            self.waveform.update()
            return

        pos = min(end, start + (time.monotonic() - t0))
        if mode == "cursor":
            self.waveform.last_click_time = pos
            self.waveform.follow_playback(pos)
        else:
            self.waveform.playback_position = pos
            self.waveform.update()

    # =========================================================================
    # ANALYSE, TÉLÉCHARGEMENT & EXTRACTION
    # =========================================================================
    def _on_update_ytdlp_clicked(self):
        self._set_buttons_enabled(False)
        threading.Thread(target=self._run_update_ytdlp_thread, daemon=True).start()

    def _run_update_ytdlp_thread(self):
        try:
            self.engine.get_ytdlp_executable(force=True, progress_cb=self._progressUpdated.emit)
            deno_status = self.engine.ensure_deno(progress_cb=self._progressUpdated.emit)
            self._progressUpdated.emit(1.0, f"Moteur yt-dlp mis à jour ; {deno_status}.", False)
        except Exception as err:
            self._progressUpdated.emit(0.0, "Erreur lors de la mise à jour", False)
            self._errorOccurred.emit("Erreur", f"Impossible de mettre à jour le moteur :\n{err}")
        finally:
            self._buttonsEnabledChanged.emit(True)

    def _on_analyze_clicked(self):
        if self.btn_analyze.text().startswith("⏹"):
            self.engine.cancel_requested = True
            self.btn_analyze.setEnabled(False)
            self._set_progress(None, "Arrêt en cours...", True)
            if self.engine.active_process and self.engine.active_process.poll() is None:
                terminate_process_group(self.engine.active_process)
            return

        source_mode = "url" if self.source_tabs.currentIndex() == 0 else "file"
        source_url = self.entry_url.text().strip()
        source_file = self.entry_file.text().strip()

        if source_mode == "file" and source_file.lower().endswith(".csplit.json") and os.path.isfile(source_file):
            self.open_project_from_path(source_file)
            return

        self.stop_audio_preview()
        self.engine.cancel_requested = False
        self.detected_segments = []
        self.markers = []
        self._last_added_marker = None
        self.undo_stack = []
        self.selected_track_idx = -1
        self.btn_wave_zoom.setChecked(False)
        self.waveform.peaks = []
        self.waveform.segments = []
        self.waveform.markers = []
        self.waveform.last_click_time = None
        self.waveform.reset_view()

        src_id = self._source_identity(source_mode, source_url, source_file)
        if src_id is not None and src_id != self._last_analyzed_source:
            self.web_cover_candidates.clear()

        source_changed = src_id is not None and (
            (self._last_analyzed_source is not None and src_id != self._last_analyzed_source)
            or self._autosave_session_restored
        )
        if source_changed:
            self.entry_artist.clear()
            self.entry_album.clear()
            self._year_manually_modified = False
            self._setting_year_programmatically = True
            try:
                self.entry_year.setText(self.default_year)
            finally:
                self._setting_year_programmatically = False
            self.update_cover_preview(None)
            self._autosave_session_restored = False

        settings = {
            "source_mode": source_mode,
            "source_url": source_url,
            "browser_cookies": self.selected_browser_cookie,
            "source_file": source_file,
            "source_identity": src_id,
            "source_changed": source_changed,
            "analysis_mode": "chapters" if self.mode_tabs.currentIndex() == 0 else "silence",
            "silence_threshold": self.spin_thresh.value(),
            "silence_duration": self.spin_dur.value(),
            "minimum_track_duration": self.spin_min_track.value(),
        }
        self._set_buttons_enabled(False)
        threading.Thread(target=self._run_analysis_thread, args=(settings,), daemon=True).start()

    def _run_analysis_thread(self, settings: dict):
        try:
            ffm, ffp = self.engine.ensure_ffmpeg(progress_cb=self._progressUpdated.emit)
            is_url = settings["source_mode"] == "url"
            video_info = None
            if is_url:
                ytdlp = self.engine.get_ytdlp_executable(progress_cb=self._progressUpdated.emit)
                tf, thumb_f, video_info = self.engine.download_from_url(
                    ytdlp,
                    ffm,
                    settings["source_url"],
                    browser_cookies=settings["browser_cookies"],
                    progress_cb=self._progressUpdated.emit,
                )
                if thumb_f:
                    self._coverUpdated.emit(thumb_f, True)
            else:
                tf = settings["source_file"]
                if not tf or not os.path.isfile(tf):
                    raise ValueError("Veuillez sélectionner un fichier audio ou vidéo valide.")

            if settings["source_changed"] or self.current_target_file != tf:
                self.current_project_path = None
                artist, album, year = ConcertEngine.parse_auto_metadata(tf, video_info)
                self._metadataAutofilled.emit(artist or "", album or "", year or "")

            self.current_target_file = tf
            prep_msg = "Extraction audio terminée, préparation de l'analyse..." if is_url else "Préparation de l'analyse..."
            self._progressUpdated.emit(None, prep_msg, True)

            tdur = self.engine.get_duration(ffp, tf)
            self.total_duration = tdur

            self._progressUpdated.emit(None, "Détection des silences et chapitres...", True)
            if settings["analysis_mode"] == "chapters":
                segs = self.engine.detect_chapters(ffp, tf, tdur)
            else:
                segs = self.engine.detect_silences(
                    ffm,
                    tf,
                    tdur,
                    int(settings["silence_threshold"]),
                    float(settings["silence_duration"]),
                    float(settings["minimum_track_duration"]),
                )

            self._progressUpdated.emit(None, "Génération de l'onde sonore...", True)
            peaks = self.engine.compute_waveform(ffm, tf, num_bins=12000)

            if settings["source_identity"] is not None:
                self._last_analyzed_source = settings["source_identity"]

            self._analysisFinished.emit(segs, tdur, peaks)
            status = (
                "Prêt (onde sonore indisponible)"
                if tdur > 0 and not peaks
                else f"Prêt : {len(segs)} pistes détectées."
            )
            self._progressUpdated.emit(1.0, status,
                False
            )
        except InterruptedError:
            self._progressUpdated.emit(0.0, "Analyse interrompue.", False)
        except VideoDownloadError as err:
            self._progressUpdated.emit(0.0, "Erreur de téléchargement", False)
            self._videoDownloadError.emit(str(err))
        except Exception as err:
            self._progressUpdated.emit(0.0, "Erreur d'analyse", False)
            self._errorOccurred.emit("Erreur d'analyse", str(err))
        finally:
            self._buttonsEnabledChanged.emit(True)

    def _on_analysis_finished_ui(self, segs: list, total_dur: float, peaks: list):
        self.detected_segments = segs
        self.total_duration = total_dur
        self.waveform.peaks = peaks
        self.waveform.total_duration = total_dur
        self._populate_tree(segs, total_dur)
        self.table.setFocus()

    def _on_metadata_autofilled_ui(self, artist: str, album: str, year: str):
        if artist and not self.entry_artist.text().strip():
            self.entry_artist.setText(artist)
        if album and not self.entry_album.text().strip():
            self.entry_album.setText(album)
        cur_year = self.entry_year.text().strip()
        if year and not self._year_manually_modified and (not cur_year or cur_year == self.default_year):
            self._setting_year_programmatically = True
            try:
                self.entry_year.setText(year)
            finally:
                self._setting_year_programmatically = False

    def _on_video_download_error_ui(self, msg: str):
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle("Erreur de téléchargement")
        box.setText("Erreur de téléchargement")
        box.setInformativeText(msg)
        box.addButton("Fermer", QMessageBox.ButtonRole.RejectRole)
        btn_repair = box.addButton("🔄 Réparer maintenant", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(btn_repair)
        box.exec()
        if box.clickedButton() == btn_repair:
            self._on_update_ytdlp_clicked()

    def _on_extract_clicked(self):
        self.stop_audio_preview()
        settings = {
            "segments": list(self.detected_segments),
            "source_file": self.current_target_file,
            "cover_path": self.current_cover_path,
            "cover_crop_state": self.cover_area.get_crop_state(),
            "format": self.combo_fmt.currentText(),
            "artist": self.entry_artist.text().strip(),
            "album": self.entry_album.text().strip(),
            "year": self.entry_year.text().strip(),
            "output_dir": self.entry_out.text().strip(),
            "fade": self.chk_fade.isChecked(),
            "normalize": self.chk_norm.isChecked(),
            "trim_silence": self.chk_trim_silence.isChecked(),
            "mastering_preset": self.combo_mastering.currentText(),
        }
        self._set_buttons_enabled(False)
        threading.Thread(target=self._run_extraction_thread, args=(settings,), daemon=True).start()

    def _run_extraction_thread(self, settings: dict):
        try:
            out_dir = self.engine.export_segments(
                settings,
                compute_cover_crop_from_file,
                progress_cb=self._progressUpdated.emit,
            )
            tot = sum(1 for seg in settings["segments"] if seg[3])
            self._progressUpdated.emit(1.0, f"Terminé ! {tot} pistes extraites.", False)
            self._extractionFinished.emit(out_dir, tot)
        except Exception as err:
            self._progressUpdated.emit(0.0, "Erreur", False)
            self._errorOccurred.emit("Erreur d'extraction", str(err))
        finally:
            self._buttonsEnabledChanged.emit(True)

    def _on_extraction_finished_ui(self, out_dir: str, count: int):
        self.last_output_folder = out_dir
        self._extraction_succeeded = True
        self._clear_autosave_file()
        self.btn_open_folder.setEnabled(True)
        QMessageBox.information(
            self,
            "Extraction terminée",
            f"{count} pistes enregistrées dans :\n{out_dir}",
        )

    def _source_identity(self, source_mode: str, source_url: str, source_file: str):
        src = source_url.strip() if source_mode == "url" else source_file.strip()
        if not src:
            return None
        if source_mode != "url":
            src = os.path.normcase(os.path.abspath(os.path.expanduser(src)))
        return source_mode, src

    def _build_project_data(self) -> dict | None:
        if not self.current_target_file:
            return None
        return {
            "format_version": 1,
            "source_file": os.path.abspath(self.current_target_file),
            "source_mode": "url" if self.source_tabs.currentIndex() == 0 else "local",
            "source_url": self.entry_url.text().strip(),
            "browser_cookies": self.selected_browser_cookie,
            "output_dir": self.entry_out.text().strip(),
            "metadata": {
                "artist": self.entry_artist.text(),
                "album": self.entry_album.text(),
                "year": self.entry_year.text(),
                "export_format": self.combo_fmt.currentText(),
                "fade": self.chk_fade.isChecked(),
                "normalize": self.chk_norm.isChecked(),
                "trim_silence": self.chk_trim_silence.isChecked(),
                "mastering_preset": self.combo_mastering.currentText(),
            },
            "cover_path": self.current_cover_path,
            "cover_crop_offset": self.cover_area.get_crop_state()[0],
            "cover_crop_offset_y": self.cover_area.get_crop_state()[1],
            "cover_zoom": self.cover_area.get_crop_state()[2],
            "segments": [
                {"start": s, "end": e, "title": t, "enabled": en}
                for s, e, t, en in self.detected_segments
            ],
            "markers": list(self.markers),
        }

    def _add_cover_data(self, project: dict):
        cover_path = project.get("cover_path")
        if not cover_path or not os.path.isfile(cover_path):
            return
        st = os.stat(cover_path)
        key = (os.path.abspath(cover_path), st.st_mtime_ns, st.st_size)
        with self._cover_base64_lock:
            if key != self._cover_base64_key:
                with open(cover_path, "rb") as f:
                    self._cover_base64_cache = base64.b64encode(f.read()).decode("ascii")
                self._cover_base64_key = key
            project["cover_base64"] = self._cover_base64_cache

    def _schedule_autosave(self, *_args):
        if self._autosave_suspended or self._closing or not self.current_target_file or not self.detected_segments:
            return
        self._autosave_dirty = True
        self._autosave_clear_requested = False
        self._extraction_succeeded = False
        with self._autosave_state_lock:
            self._autosave_generation += 1
        self._autosave_timer.start(1000)

    def _on_autosave_timer(self):
        if self._autosave_suspended or self._closing or not self.current_target_file or not self.detected_segments:
            return
        with self._autosave_state_lock:
            gen = self._autosave_generation
        project = self._build_project_data()
        if project is not None:
            threading.Thread(
                target=self._write_autosave_snapshot,
                args=(project, gen),
                daemon=True,
            ).start()

    def _write_autosave_snapshot(self, project: dict, gen: int):
        temp_path = None
        with self._autosave_write_lock:
            with self._autosave_state_lock:
                if gen != self._autosave_generation:
                    return
            try:
                self._add_cover_data(project)
                pdir = os.path.dirname(self._autosave_path)
                os.makedirs(pdir, exist_ok=True)
                fd, temp_path = tempfile.mkstemp(prefix=".autosave-", suffix=".tmp", dir=pdir)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(project, f, ensure_ascii=False, indent=2)
                    f.write("\n")
                os.replace(temp_path, self._autosave_path)
            except Exception:
                if temp_path and os.path.exists(temp_path):
                    try:
                        os.remove(temp_path)
                    except OSError:
                        pass

    def _clear_autosave_file(self, wait: bool = False):
        self._autosave_dirty = False
        self._autosave_clear_requested = True
        self._autosave_timer.stop()
        with self._autosave_state_lock:
            self._autosave_generation += 1
            gen = self._autosave_generation

        def remove_worker():
            try:
                with self._autosave_write_lock:
                    with self._autosave_state_lock:
                        if gen != self._autosave_generation:
                            return
                    try:
                        os.remove(self._autosave_path)
                    except FileNotFoundError:
                        pass
                    except OSError:
                        pass
            finally:
                self._cleanup_stale_temp_dirs()

        if wait:
            remove_worker()
        else:
            threading.Thread(target=remove_worker, daemon=True).start()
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
        if not os.path.isfile(self._autosave_path):
            self._cleanup_stale_temp_dirs()
            return
        try:
            with open(self._autosave_path, "r", encoding="utf-8") as f:
                project = ConcertEngine.validate_project(json.load(f), self._autosave_path)
            if not os.path.isfile(project["source_file"]) and not project["source_url"]:
                raise ValueError("Source introuvable")
            if not project["segments"]:
                raise ValueError("Aucune piste")
        except Exception:
            self._clear_autosave_file()
            self._cleanup_stale_temp_dirs()
            return

        reply = QMessageBox.question(
            self,
            "Session interrompue retrouvée",
            "Une session interrompue a été retrouvée.\n\nSouhaitez-vous restaurer la dernière sauvegarde automatique ?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.open_project_from_path(self._autosave_path, allow_source_redownload=True)
        else:
            self._clear_autosave_file()
        self._cleanup_stale_temp_dirs()

    def _on_save_project_clicked(self):
        if not self.current_target_file or not os.path.isfile(self.current_target_file):
            QMessageBox.critical(self, "Erreur", "Aucun fichier audio source valide à enregistrer dans le projet.")
            return
        if self.current_project_path:
            self.save_project_to_path(self.current_project_path)
            return

        name = self.entry_album.text().strip() or os.path.splitext(os.path.basename(self.current_target_file))[0]
        default_path = os.path.join(
            self.entry_out.text().strip() or os.path.expanduser("~"),
            f"{ConcertEngine.sanitize_filename(name)}.csplit.json",
        )
        filepath, _ = QFileDialog.getSaveFileName(
            self,
            "Enregistrer le projet",
            default_path,
            "Projets ConcertSplitter (*.csplit.json)",
        )
        if filepath:
            self.save_project_to_path(filepath)

    def save_project_to_path(self, filepath: str) -> bool:
        if not filepath.lower().endswith(".csplit.json"):
            filepath += ".csplit.json"
        project = self._build_project_data()
        if project is None:
            return False

        temp_path = None
        try:
            self._add_cover_data(project)
            pdir = os.path.dirname(os.path.abspath(filepath))
            fd, temp_path = tempfile.mkstemp(prefix=".csplit-", suffix=".tmp", dir=pdir)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(project, f, ensure_ascii=False, indent=2)
                f.write("\n")
            os.replace(temp_path, filepath)
        except Exception as err:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
            QMessageBox.critical(self, "Erreur", f"Impossible d'enregistrer le projet :\n{err}")
            return False

        self.current_project_path = os.path.abspath(filepath)
        self._clear_autosave_file()
        self._set_progress(1.0, f"Projet enregistré : {os.path.basename(filepath)}", False)
        return True

    def _on_open_project_clicked(self):
        filepath, _ = QFileDialog.getOpenFileName(
            self,
            "Ouvrir un projet",
            self.entry_out.text().strip() or os.path.expanduser("~"),
            "Projets ConcertSplitter (*.csplit.json)",
        )
        if filepath:
            self.open_project_from_path(filepath)

    def open_project_from_path(self, filepath: str, allow_source_redownload: bool = False) -> bool:
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                project = ConcertEngine.validate_project(json.load(f), filepath)
        except Exception as err:
            QMessageBox.critical(self, "Erreur", f"Impossible d'ouvrir le projet :\n{err}")
            return False

        if not os.path.isfile(project["source_file"]):
            if project["source_url"]:
                if not allow_source_redownload:
                    reply = QMessageBox.question(
                        self,
                        "Source introuvable",
                        f"La source du projet est introuvable :\n{project['source_file']}\n\n"
                        f"Souhaitez-vous la retélécharger depuis cette URL ?\n{project['source_url']}",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    )
                    if reply != QMessageBox.StandardButton.Yes:
                        return False
            else:
                QMessageBox.critical(
                    self,
                    "Erreur",
                    f"Le fichier audio source du projet est introuvable :\n{project['source_file']}",
                )
                return False

        project["project_path"] = os.path.abspath(filepath)
        self.stop_audio_preview()
        self.engine.cancel_requested = False
        self._set_buttons_enabled(False)
        self._set_progress(None, "Chargement du projet et de l'onde sonore...", True)
        threading.Thread(target=self._load_project_thread, args=(project,), daemon=True).start()
        return True

    def _load_project_thread(self, project: dict):
        try:
            ffm, ffp = self.engine.ensure_ffmpeg(progress_cb=self._progressUpdated.emit)
            if not os.path.isfile(project["source_file"]) and project["source_url"]:
                ytdlp = self.engine.get_ytdlp_executable(progress_cb=self._progressUpdated.emit)
                dl_file, _, _ = self.engine.download_from_url(
                    ytdlp,
                    ffm,
                    project["source_url"],
                    restoring_project=True,
                    browser_cookies=project["browser_cookies"],
                    progress_cb=self._progressUpdated.emit,
                )
                if not dl_file or not os.path.isfile(dl_file):
                    raise RuntimeError("Le téléchargement n'a produit aucun fichier audio exploitable.")
                project["source_file"] = dl_file

            duration = self.engine.get_duration(ffp, project["source_file"])
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError("La durée du fichier audio source est invalide.")

            self._progressUpdated.emit(None, "Génération de l'onde sonore...", True)
            peaks = self.engine.compute_waveform(ffm, project["source_file"], num_bins=12000)
            if not peaks:
                raise RuntimeError("Impossible de générer l'onde sonore depuis le fichier audio source.")

            adjusted = []
            for s, e, t, en in project["segments"]:
                if s >= duration:
                    raise ValueError("Une piste du projet dépasse la durée du fichier audio source.")
                adjusted.append((s, min(e, duration), t, en))
            project["segments"] = adjusted
            project["markers"] = ConcertEngine.normalize_markers(project["markers"], duration)

            if project["cover_bytes"] is not None:
                restored_cov = os.path.join(self.temp_dir, "cover_restored.jpg")
                with open(restored_cov, "wb") as f:
                    f.write(project["cover_bytes"])
                if QImage(restored_cov).isNull():
                    raise ValueError("La pochette intégrée au projet n'est pas une image valide.")
                project["restored_cover_path"] = restored_cov

            self._projectLoaded.emit(project, duration, peaks)
        except Exception as err:
            self._progressUpdated.emit(0.0, "Erreur de chargement du projet", False)
            self._errorOccurred.emit("Erreur", f"Impossible de charger le projet :\n{err}")
        finally:
            self._buttonsEnabledChanged.emit(True)

    def _on_project_loaded_ui(self, project: dict, duration: float, peaks: list):
        self._autosave_suspended = True
        meta = project["metadata"]
        self.stop_audio_preview()
        self.current_target_file = project["source_file"]

        loaded_path = os.path.abspath(project["project_path"])
        if self.current_project_path != loaded_path:
            self.web_cover_candidates.clear()
        self.current_project_path = (
            None if loaded_path == os.path.abspath(self._autosave_path) else loaded_path
        )

        if project["source_mode"] == "url":
            self.engine.cached_url = project["source_url"]
            self.engine.cached_downloaded_file = self.current_target_file
        else:
            self.engine.cached_url = None
            self.engine.cached_downloaded_file = None

        self.entry_file.setText(self.current_target_file)
        self.entry_url.setText(project["source_url"])
        self._select_browser_cookie(project["browser_cookies"])
        self.entry_out.setText(project["output_dir"])
        self.source_tabs.setCurrentIndex(0 if project["source_mode"] == "url" else 1)

        self.entry_artist.setText(meta["artist"])
        self.entry_album.setText(meta["album"])
        self._year_manually_modified = bool(meta["year"].strip())
        self._setting_year_programmatically = True
        try:
            self.entry_year.setText(meta["year"])
        finally:
            self._setting_year_programmatically = False

        self.combo_fmt.setCurrentIndex(EXPORT_FORMATS.index(meta["export_format"]))
        self.chk_fade.setChecked(meta["fade"])
        self.chk_norm.setChecked(meta["normalize"])
        self.chk_trim_silence.setChecked(meta["trim_silence"])
        self.combo_mastering.setCurrentIndex(MASTERING_PRESETS.index(meta["mastering_preset"]))

        cov_path = project.get("restored_cover_path")
        if not (cov_path and os.path.isfile(cov_path)):
            cov_path = project["cover_path"]
        self.current_cover_path = None
        self.cover_area.set_crop_state(
            project["cover_crop_offset"],
            project["cover_crop_offset_y"],
            project["cover_zoom"],
        )
        self._last_analyzed_source = (
            None
            if loaded_path == os.path.abspath(self._autosave_path)
            else self._source_identity(project["source_mode"], project["source_url"], project["source_file"])
        )
        self._autosave_session_restored = loaded_path == os.path.abspath(self._autosave_path)
        self.update_cover_preview(cov_path if cov_path and os.path.isfile(cov_path) else None, reset_crop=False)

        self.total_duration = duration
        self.waveform.total_duration = duration
        self.waveform.peaks = peaks
        self.detected_segments = list(project["segments"])
        self.markers = list(project["markers"])
        self._last_added_marker = None
        self.undo_stack.clear()
        self.waveform.last_click_time = None
        self.selected_track_idx = -1
        self.btn_wave_zoom.setChecked(False)
        self.waveform.reset_view()
        self._populate_tree(self.detected_segments, duration)
        self._set_progress(1.0, f"Projet chargé : {len(self.detected_segments)} pistes.", False)
        self._set_buttons_enabled(True)
        self._autosave_suspended = False
        self.table.setFocus()


    def _apply_macos_style(self):
        if sys.platform != "darwin":
            return
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        try:
            QApplication.styleHints().colorSchemeChanged.connect(lambda *_: self._refresh_macos_palette())
        except Exception:
            pass
        self._refresh_macos_palette()

    def _refresh_macos_palette(self):
        is_dark = True
        try:
            scheme = QApplication.styleHints().colorScheme()
            if scheme == Qt.ColorScheme.Light:
                is_dark = False
            elif scheme == Qt.ColorScheme.Unknown:
                is_dark = self.palette().window().color().lightness() < 128
        except Exception:
            is_dark = self.palette().window().color().lightness() < 128

        if is_dark:
            accent, accent_hover, accent_press = "#0A84FF", "#2B95FF", "#0066CC"
            accent_dis_bg, accent_dis_fg = "rgba(10, 132, 255, 0.35)", "rgba(255, 255, 255, 0.5)"
            win_bg = "#1e1e1e"
            tbl_bg, tbl_alt, tbl_fg = "#232323", "#292929", "#eaeaea"
            hdr_bg, hdr_fg, hdr_border = "#2b2b2b", "#b0b0b0", "#3a3a3a"
            pane_bg, pane_border = "#262626", "#383838"
            inp_bg, inp_border, inp_fg = "#2a2a2a", "#3e3e3e", "#f0f0f0"
            btn_bg, btn_hover, btn_border, btn_fg = "#363636", "#424242", "#454545", "#f0f0f0"
            btn_dis_bg, btn_dis_border, btn_dis_fg = "#282828", "#323232", "#666666"
        else:
            accent, accent_hover, accent_press = "#007AFF", "#1A88FF", "#0062CC"
            accent_dis_bg, accent_dis_fg = "rgba(0, 122, 255, 0.32)", "rgba(255, 255, 255, 0.85)"
            win_bg = "#f5f5f7"
            tbl_bg, tbl_alt, tbl_fg = "#ffffff", "#f4f5f7", "#1d1d1f"
            hdr_bg, hdr_fg, hdr_border = "#ededf0", "#555558", "#d2d2d7"
            pane_bg, pane_border = "#ffffff", "#d2d2d7"
            inp_bg, inp_border, inp_fg = "#ffffff", "#c7c7cc", "#1d1d1f"
            btn_bg, btn_hover, btn_border, btn_fg = "#ffffff", "#f0f0f5", "#c7c7cc", "#1d1d1f"
            btn_dis_bg, btn_dis_border, btn_dis_fg = "#ececef", "#dcdce0", "#99999e"

        primary_btn_css = (
            f"QPushButton {{ background-color: {accent}; color: white; font-weight: bold; "
            f"border-radius: 6px; padding: 6px 14px; border: none; }} "
            f"QPushButton:hover {{ background-color: {accent_hover}; }} "
            f"QPushButton:pressed {{ background-color: {accent_press}; }} "
            f"QPushButton:disabled {{ background-color: {accent_dis_bg}; color: {accent_dis_fg}; }}"
        )
        self.btn_analyze.setStyleSheet(primary_btn_css)
        self.btn_extract.setStyleSheet(primary_btn_css)

        self.setStyleSheet(f"""
            QMainWindow {{ background-color: {win_bg}; }}
            QTableWidget {{
                background-color: {tbl_bg};
                alternate-background-color: {tbl_alt};
                color: {tbl_fg};
                border: 1px solid {pane_border};
                border-radius: 8px;
                gridline-color: transparent;
                selection-background-color: {accent};
                selection-color: white;
            }}
            QHeaderView::section {{
                background-color: {hdr_bg};
                color: {hdr_fg};
                border: none;
                border-bottom: 1px solid {hdr_border};
                padding: 5px 6px;
                font-weight: 600;
            }}
            QTabWidget::pane {{
                border: 1px solid {pane_border};
                border-radius: 8px;
                background-color: {pane_bg};
                top: -1px;
            }}
            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
                border: 1px solid {inp_border};
                border-radius: 6px;
                padding: 3px 6px;
                background-color: {inp_bg};
                color: {inp_fg};
            }}
            QLineEdit:focus {{ border: 1px solid {accent}; }}
            QPushButton, QToolButton {{
                border-radius: 6px;
                padding: 4px 10px;
                background-color: {btn_bg};
                border: 1px solid {btn_border};
                color: {btn_fg};
            }}
            QPushButton:hover, QToolButton:hover {{ background-color: {btn_hover}; }}
            QPushButton:disabled, QToolButton:disabled {{
                background-color: {btn_dis_bg};
                border-color: {btn_dis_border};
                color: {btn_dis_fg};
            }}
        """)

    def closeEvent(self, event):
        self._closing = True
        self._autosave_timer.stop()
        self.stop_audio_preview(reset_controls=False)
        if self._extraction_succeeded or self._autosave_clear_requested:
            self._clear_autosave_file(wait=True)
        elif self._autosave_dirty:
            project = self._build_project_data()
            if project is not None:
                with self._autosave_state_lock:
                    gen = self._autosave_generation
                self._write_autosave_snapshot(project, gen)
        if self.temp_dir and os.path.exists(self.temp_dir) and (
            self._extraction_succeeded or not os.path.isfile(self._autosave_path)
        ):
            shutil.rmtree(self.temp_dir, ignore_errors=True)
        super().closeEvent(event)


from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator


def main():
    QApplication.setApplicationName("ConcertSplitter")
    QApplication.setApplicationVersion(APP_VERSION)
    QApplication.setOrganizationName("Phigen")

    QLocale.setDefault(QLocale(QLocale.Language.French, QLocale.Country.France))
    app = QApplication(sys.argv); _tr = QTranslator(app); _tr.load("qtbase_fr", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)) and app.installTranslator(_tr)
    window = ConcertSplitterMainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
