import atexit
import datetime
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import threading
import urllib.parse
import urllib.request
import webbrowser
import zipfile

APP_VERSION = "1.2.0"

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

class ConcertSplitterWindow(Gtk.Window):
    def __init__(self):
        super().__init__(title="ConcertSplitter — Téléchargeur & Découpeur Audio")
        self.set_default_size(850, 880)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_border_width(14)

        header = Gtk.HeaderBar()
        header.set_show_close_button(True)
        header.props.title = f"ConcertSplitter v{APP_VERSION}"
        header.props.subtitle = "Téléchargement, édition et découpage de concerts"

        self.btn_update_yt = Gtk.Button(label="🔄 Réparer le moteur vidéo")
        self.btn_update_yt.get_style_context().add_class("destructive-action")
        self.btn_update_yt.set_tooltip_text("Une mise à jour du moteur de téléchargement est recommandée suite à une erreur")
        self.btn_update_yt.set_no_show_all(True)
        self.btn_update_yt.hide()
        self.btn_update_yt.connect("clicked", self.on_update_ytdlp_clicked)
        header.pack_end(self.btn_update_yt)
        self.set_titlebar(header)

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
        self.current_target_file = None
        self.current_cover_path = None
        self.last_output_folder = None
        self.total_duration = 0.0
        self.detected_segments = []
        self.preview_process = None
        self.preview_temp_file = None
        self.build_ui()

    def cleanup_temp(self):
        self.stop_audio_preview()
        if self.temp_dir and os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def build_ui(self):
        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(main_box)

        frame_src = Gtk.Frame(label=" 1. Source du concert ")
        main_box.pack_start(frame_src, False, False, 0)
        grid_src = Gtk.Grid(column_spacing=10, row_spacing=6, margin=10)
        frame_src.add(grid_src)

        self.rb_url = Gtk.RadioButton.new_with_label_from_widget(None, "Depuis une URL (Arte, YouTube, etc.) :")
        self.rb_url.connect("toggled", self.on_source_toggled)
        grid_src.attach(self.rb_url, 0, 0, 3, 1)

        self.entry_url = Gtk.Entry()
        self.entry_url.set_placeholder_text("https://arte.tv...")
        self.entry_url.set_hexpand(True)
        grid_src.attach(self.entry_url, 0, 1, 3, 1)

        self.rb_file = Gtk.RadioButton.new_with_label_from_widget(self.rb_url, "Depuis un fichier déjà téléchargé :")
        grid_src.attach(self.rb_file, 0, 2, 3, 1)

        self.entry_file = Gtk.Entry()
        self.entry_file.set_placeholder_text("Sélectionner une vidéo ou un fichier audio...")
        self.entry_file.set_hexpand(True)
        grid_src.attach(self.entry_file, 0, 3, 2, 1)

        self.btn_browse_in = Gtk.Button(label="Parcourir...")
        self.btn_browse_in.connect("clicked", self.on_browse_input)
        grid_src.attach(self.btn_browse_in, 2, 3, 1, 1)

        grid_src.attach(Gtk.Label(label="Dossier de sortie :", xalign=0), 0, 4, 1, 1)
        self.entry_out = Gtk.Entry()
        self.entry_out.set_text(os.path.join(os.path.expanduser("~"), "Musique", "Concerts"))
        self.entry_out.set_hexpand(True)
        grid_src.attach(self.entry_out, 1, 4, 1, 1)

        btn_browse_out = Gtk.Button(label="Parcourir...")
        btn_browse_out.connect("clicked", self.on_browse_output)
        grid_src.attach(btn_browse_out, 2, 4, 1, 1)

        hbox_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        main_box.pack_start(hbox_mid, False, False, 0)

        vbox_left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        hbox_mid.pack_start(vbox_left, True, True, 0)

        frame_mode = Gtk.Frame(label=" 2. Réglages de détection ")
        vbox_left.pack_start(frame_mode, False, False, 0)
        box_mode = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=10)
        frame_mode.add(box_mode)

        self.rb_chapters = Gtk.RadioButton.new_with_label_from_widget(None, "Automatique par chapitres intégrés")
        self.rb_chapters.connect("toggled", self.on_mode_toggled)
        box_mode.pack_start(self.rb_chapters, False, False, 0)

        self.rb_silence = Gtk.RadioButton.new_with_label_from_widget(self.rb_chapters, "Automatique par détection de silences")
        box_mode.pack_start(self.rb_silence, False, False, 0)

        self.box_silence_opts = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, margin_start=20)
        box_mode.pack_start(self.box_silence_opts, False, False, 0)

        self.box_silence_opts.pack_start(Gtk.Label(label="Seuil (dB) :"), False, False, 0)
        self.spin_thresh = Gtk.SpinButton.new_with_range(-70, -10, 1)
        self.spin_thresh.set_value(-35)
        self.box_silence_opts.pack_start(self.spin_thresh, False, False, 0)

        self.box_silence_opts.pack_start(Gtk.Label(label="Silence (s) :"), False, False, 0)
        self.spin_dur = Gtk.SpinButton.new_with_range(0.5, 15.0, 0.5)
        self.spin_dur.set_value(2.5)
        self.spin_dur.set_digits(1)
        self.box_silence_opts.pack_start(self.spin_dur, False, False, 0)

        self.box_silence_opts.pack_start(Gtk.Label(label="Piste min (s) :"), False, False, 0)
        self.spin_min_track = Gtk.SpinButton.new_with_range(15, 600, 15)
        self.spin_min_track.set_value(90)
        self.box_silence_opts.pack_start(self.spin_min_track, False, False, 0)

        frame_tags = Gtk.Frame(label=" Informations de l'album (Tags) ")
        vbox_left.pack_start(frame_tags, False, False, 0)
        grid_tags = Gtk.Grid(column_spacing=8, row_spacing=6, margin=10)
        frame_tags.add(grid_tags)

        grid_tags.attach(Gtk.Label(label="Artiste :", xalign=0), 0, 0, 1, 1)
        self.entry_artist = Gtk.Entry()
        self.entry_artist.set_hexpand(True)
        grid_tags.attach(self.entry_artist, 1, 0, 1, 1)

        grid_tags.attach(Gtk.Label(label="Année :", xalign=0), 2, 0, 1, 1)
        self.entry_year = Gtk.Entry()
        self.entry_year.set_width_chars(6)
        self.entry_year.set_max_length(4)
        self.entry_year.set_text(str(datetime.date.today().year))
        grid_tags.attach(self.entry_year, 3, 0, 1, 1)

        grid_tags.attach(Gtk.Label(label="Album :", xalign=0), 0, 1, 1, 1)
        self.entry_album = Gtk.Entry()
        self.entry_album.set_hexpand(True)
        grid_tags.attach(self.entry_album, 1, 1, 3, 1)

        frame_cover = Gtk.Frame(label=" Pochette (1:1) ")
        hbox_mid.pack_start(frame_cover, False, False, 0)
        box_cover = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=10)
        frame_cover.add(box_cover)

        self.img_cover = Gtk.Image()
        self.img_cover.set_size_request(125, 125)
        self.set_default_cover_icon()
        box_cover.pack_start(self.img_cover, True, True, 0)

        box_cover_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, halign=Gtk.Align.CENTER)
        box_cover.pack_start(box_cover_btns, False, False, 0)

        self.btn_choose_cover = Gtk.Button(label="Fichier")
        self.btn_choose_cover.connect("clicked", self.on_choose_cover_clicked)
        box_cover_btns.pack_start(self.btn_choose_cover, False, False, 0)

        self.btn_web_cover = Gtk.Button(label="Web")
        self.btn_web_cover.set_tooltip_text("Rechercher une pochette en ligne")
        self.btn_web_cover.connect("clicked", self.on_web_cover_clicked)
        box_cover_btns.pack_start(self.btn_web_cover, False, False, 0)

        self.btn_paste_cover = Gtk.Button(label="Coller")
        self.btn_paste_cover.set_tooltip_text("Coller une image copiée depuis le navigateur")
        self.btn_paste_cover.connect("clicked", self.on_paste_cover_clicked)
        box_cover_btns.pack_start(self.btn_paste_cover, False, False, 0)

        self.btn_clear_cover = Gtk.Button(label="✕")
        self.btn_clear_cover.set_sensitive(False)
        self.btn_clear_cover.connect("clicked", self.on_clear_cover_clicked)
        box_cover_btns.pack_start(self.btn_clear_cover, False, False, 0)

        box_analyze = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        main_box.pack_start(box_analyze, False, False, 0)

        self.btn_analyze = Gtk.Button(label="1. Analyser et prévisualiser les pistes")
        self.btn_analyze.get_style_context().add_class("suggested-action")
        self.btn_analyze.connect("clicked", self.on_analyze_clicked)
        box_analyze.pack_start(self.btn_analyze, False, False, 0)

        self.lbl_summary = Gtk.Label(label="Aucune analyse effectuée", xalign=1)
        box_analyze.pack_end(self.lbl_summary, True, True, 0)

        frame_prev = Gtk.Frame(label=" 3. Prévisualisation et édition des pistes (double-clic pour renommer) ")
        main_box.pack_start(frame_prev, True, True, 0)
        box_prev_inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=10)
        frame_prev.add(box_prev_inner)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_shadow_type(Gtk.ShadowType.IN)
        box_prev_inner.pack_start(scrolled, True, True, 0)

        self.liststore = Gtk.ListStore(str, str, str, str, str)
        self.treeview = Gtk.TreeView(model=self.liststore)
        self.treeview.connect("key-press-event", self.on_tree_key_press)

        selection = self.treeview.get_selection()
        selection.set_mode(Gtk.SelectionMode.MULTIPLE)
        selection.connect("changed", self.on_selection_changed)

        r_num = Gtk.CellRendererText()
        r_num.set_property("xalign", 0.5)
        c_num = Gtk.TreeViewColumn("#", r_num, text=0)
        c_num.set_min_width(45)
        self.treeview.append_column(c_num)

        self.r_title = Gtk.CellRendererText()
        self.r_title.set_property("editable", True)
        self.r_title.connect("edited", self.on_title_edited)
        c_title = Gtk.TreeViewColumn("Nom de la piste", self.r_title, text=1)
        c_title.set_min_width(380)
        c_title.set_expand(True)
        self.treeview.append_column(c_title)

        for title, col_id in [("Début", 2), ("Fin", 3), ("Durée", 4)]:
            renderer = Gtk.CellRendererText()
            renderer.set_property("xalign", 0.5)
            if col_id in (2, 3):
                renderer.set_property("editable", True)
                renderer.connect("edited", self.on_time_edited, col_id)
            column = Gtk.TreeViewColumn(title, renderer, text=col_id)
            column.set_min_width(85)
            self.treeview.append_column(column)

        scrolled.add(self.treeview)

        box_table_tools = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box_prev_inner.pack_start(box_table_tools, False, False, 0)

        self.btn_preview_audio = Gtk.Button(label="▶ Début (8s)")
        self.btn_preview_audio.set_tooltip_text("Écouter les 8 premières secondes de la piste")
        self.btn_preview_audio.set_sensitive(False)
        self.btn_preview_audio.connect("clicked", lambda w: self.on_preview_audio_clicked(w, mode="start"))
        box_table_tools.pack_start(self.btn_preview_audio, False, False, 0)

        self.btn_preview_end = Gtk.Button(label="▶ Fin (5s)")
        self.btn_preview_end.set_tooltip_text("Écouter les 5 dernières secondes de la piste")
        self.btn_preview_end.set_sensitive(False)
        self.btn_preview_end.connect("clicked", lambda w: self.on_preview_audio_clicked(w, mode="end"))
        box_table_tools.pack_start(self.btn_preview_end, False, False, 0)

        box_nudge = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        box_table_tools.pack_start(box_nudge, False, False, 4)

        box_nudge.pack_start(Gtk.Label(label="Début:"), False, False, 2)
        self.btn_start_minus = Gtk.Button(label="-1s")
        self.btn_start_minus.set_sensitive(False)
        self.btn_start_minus.connect("clicked", lambda w: self.nudge_time("start", -1.0))
        box_nudge.pack_start(self.btn_start_minus, False, False, 0)

        self.btn_start_plus = Gtk.Button(label="+1s")
        self.btn_start_plus.set_sensitive(False)
        self.btn_start_plus.connect("clicked", lambda w: self.nudge_time("start", 1.0))
        box_nudge.pack_start(self.btn_start_plus, False, False, 0)

        box_nudge.pack_start(Gtk.Label(label="Fin:"), False, False, 4)
        self.btn_end_minus = Gtk.Button(label="-1s")
        self.btn_end_minus.set_sensitive(False)
        self.btn_end_minus.connect("clicked", lambda w: self.nudge_time("end", -1.0))
        box_nudge.pack_start(self.btn_end_minus, False, False, 0)

        self.btn_end_plus = Gtk.Button(label="+1s")
        self.btn_end_plus.set_sensitive(False)
        self.btn_end_plus.connect("clicked", lambda w: self.nudge_time("end", 1.0))
        box_nudge.pack_start(self.btn_end_plus, False, False, 0)

        self.btn_rename = Gtk.Button(label="Renommer")
        self.btn_rename.set_sensitive(False)
        self.btn_rename.connect("clicked", self.on_rename_clicked)
        box_table_tools.pack_start(self.btn_rename, False, False, 0)

        self.btn_paste_list = Gtk.Button(label="Coller une liste...")
        self.btn_paste_list.set_sensitive(False)
        self.btn_paste_list.connect("clicked", self.on_paste_list_clicked)
        box_table_tools.pack_start(self.btn_paste_list, False, False, 0)

        self.btn_split = Gtk.Button(label="✂️ Scinder")
        self.btn_split.set_tooltip_text("Couper la piste sélectionnée en deux morceaux")
        self.btn_split.set_sensitive(False)
        self.btn_split.connect("clicked", self.on_split_clicked)
        box_table_tools.pack_start(self.btn_split, False, False, 0)

        self.btn_merge = Gtk.Button(label="Fusionner")
        self.btn_merge.set_sensitive(False)
        self.btn_merge.connect("clicked", self.on_merge_clicked)
        box_table_tools.pack_start(self.btn_merge, False, False, 0)

        self.btn_delete = Gtk.Button(label="Supprimer")
        self.btn_delete.get_style_context().add_class("destructive-action")
        self.btn_delete.set_sensitive(False)
        self.btn_delete.connect("clicked", self.on_delete_clicked)
        box_table_tools.pack_end(self.btn_delete, False, False, 0)

        frame_bot = Gtk.Frame(label=" 4. Traitement audio et Exportation ")
        main_box.pack_start(frame_bot, False, False, 0)
        box_bot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=10)
        frame_bot.add(box_bot)

        box_audio_fx = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=18)
        box_bot.pack_start(box_audio_fx, False, False, 0)

        self.chk_fade = Gtk.CheckButton(label="Appliquer un fondu doux (0,5 s début/fin)")
        self.chk_fade.set_active(True)
        box_audio_fx.pack_start(self.chk_fade, False, False, 0)

        self.chk_norm = Gtk.CheckButton(label="Normaliser le volume sonore")
        self.chk_norm.set_active(False)
        box_audio_fx.pack_start(self.chk_norm, False, False, 0)

        self.lbl_status = Gtk.Label(label="Prêt", xalign=0)
        self.lbl_status.set_ellipsize(Pango.EllipsizeMode.END)
        box_bot.pack_start(self.lbl_status, False, False, 0)

        self.progressbar = Gtk.ProgressBar()
        box_bot.pack_start(self.progressbar, False, False, 0)

        box_export = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        box_bot.pack_start(box_export, False, False, 0)

        box_export.pack_start(Gtk.Label(label="Format audio :"), False, False, 0)
        self.combo_fmt = Gtk.ComboBoxText()
        for fmt in ["mp3", "flac", "m4a", "opus"]:
            self.combo_fmt.append_text(fmt)
        self.combo_fmt.set_active(0)
        box_export.pack_start(self.combo_fmt, False, False, 0)

        self.btn_extract = Gtk.Button(label="2. Extraire ces pistes")
        self.btn_extract.set_sensitive(False)
        self.btn_extract.connect("clicked", self.on_extract_clicked)
        box_export.pack_end(self.btn_extract, False, False, 0)

        self.btn_open_folder = Gtk.Button(label="📂 Ouvrir le dossier")
        self.btn_open_folder.set_sensitive(False)
        self.btn_open_folder.connect("clicked", self.on_open_folder_clicked)
        box_export.pack_end(self.btn_open_folder, False, False, 0)

        self.on_source_toggled(None)
        self.on_mode_toggled(None)
        self.pulse_timer_id = None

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
        btn_google.set_tooltip_text("Ouvrir la recherche dans votre navigateur web")
        hbox_search.pack_start(btn_google, False, False, 0)

        lbl_info = Gtk.Label(label="Cliquez sur Rechercher pour afficher les pochettes officielles (1:1).", xalign=0)
        box.pack_start(lbl_info, False, False, 0)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_shadow_type(Gtk.ShadowType.IN)
        box.pack_start(scrolled, True, True, 0)

        iconview = Gtk.IconView()
        liststore_covers = Gtk.ListStore(GdkPixbuf.Pixbuf, str, str)
        iconview.set_model(liststore_covers)
        iconview.set_pixbuf_column(0)
        iconview.set_text_column(1)
        iconview.set_item_width(135)
        scrolled.add(iconview)

        def open_google(_btn):
            q = urllib.parse.quote_plus(entry_q.get_text().strip() + " album cover")
            webbrowser.open("https://google.com" + f"/search?tbm=isch&q={q}")

        def do_search(_btn):
            q = entry_q.get_text().strip()
            if not q:
                return
            btn_search.set_sensitive(False)
            lbl_info.set_text("Recherche en cours...")
            liststore_covers.clear()

            def worker():
                try:
                    api_url = f"https://apple.com{urllib.parse.quote_plus(q)}&entity=album&limit=12"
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
                        loaded.append((pb, title_lbl, hi_res_url))

                    def update_ui():
                        for pb, t, u in loaded:
                            liststore_covers.append([pb, t, u])
                        lbl_info.set_text(f"{len(loaded)} pochettes trouvées (double-cliquez pour choisir)." if loaded else "Aucun résultat. Essayez Google Images ↗")
                        btn_search.set_sensitive(True)
                    GLib.idle_add(update_ui)
                except Exception as err:
                    GLib.idle_add(lbl_info.set_text, f"Erreur de recherche : {err}")
                    GLib.idle_add(btn_search.set_sensitive, True)

            threading.Thread(target=worker, daemon=True).start()

        btn_google.connect("clicked", open_google)
        btn_search.connect("clicked", do_search)
        entry_q.connect("activate", do_search)
        iconview.connect("item-activated", lambda iv, p: dialog.response(Gtk.ResponseType.OK))

        dialog.show_all()
        if default_query:
            do_search(None)

        if dialog.run() == Gtk.ResponseType.OK:
            selected = iconview.get_selected_items()
            if selected:
                tree_iter = liststore_covers.get_iter(selected[0])
                chosen_url = liststore_covers.get_value(tree_iter, 2)
                dest_cover = os.path.join(self.temp_dir, "web_cover.jpg")
                try:
                    urllib.request.urlretrieve(chosen_url, dest_cover)
                    self.update_cover_preview(dest_cover)
                except Exception as e:
                    self.show_error(f"Impossible de télécharger l'image : {e}")
        dialog.destroy()

    # --- PRÉ-ÉCOUTE AUDIO ---
    def stop_audio_preview(self):
        if self.preview_process and self.preview_process.poll() is None:
            self.preview_process.terminate()
            try:
                self.preview_process.wait(timeout=1)
            except Exception:
                self.preview_process.kill()
        self.preview_process = None
        if self.preview_temp_file and os.path.exists(self.preview_temp_file):
            try:
                os.remove(self.preview_temp_file)
            except Exception:
                pass
        self.preview_temp_file = None
        GLib.idle_add(self.btn_preview_audio.set_label, "▶ Début (8s)")
        GLib.idle_add(self.btn_preview_end.set_label, "▶ Fin (5s)")

    def on_preview_audio_clicked(self, widget, mode="start"):
        if self.preview_process and self.preview_process.poll() is None:
            self.stop_audio_preview()
            return
        selection = self.treeview.get_selection()
        _, paths = selection.get_selected_rows()
        if len(paths) != 1 or not self.current_target_file:
            return
        idx = int(paths[0].to_string())
        start, end, _ = self.detected_segments[idx]
        if mode == "start":
            play_start = start
            duration = min(8.0, end - start)
            self.btn_preview_audio.set_label("⏹ Stop")
        else:
            duration = min(5.0, end - start)
            play_start = max(start, end - duration)
            self.btn_preview_end.set_label("⏹ Stop")
        threading.Thread(target=self._run_audio_preview, args=(play_start, duration), daemon=True).start()

    def nudge_time(self, edge, delta):
        selection = self.treeview.get_selection()
        _, paths = selection.get_selected_rows()
        if len(paths) != 1:
            return
        idx = int(paths[0].to_string())
        start, end, title = self.detected_segments[idx]
        if edge == "start":
            new_start = max(0.0, min(end - 2.0, start + delta))
            self.detected_segments[idx] = (new_start, end, title)
            self.liststore[idx][2] = self.format_time(new_start)
            self.liststore[idx][4] = self.format_time(end - new_start)
        else:
            max_end = self.total_duration if self.total_duration > 0 else end + 60.0
            new_end = max(start + 2.0, min(max_end, end + delta))
            self.detected_segments[idx] = (start, new_end, title)
            self.liststore[idx][3] = self.format_time(new_end)
            self.liststore[idx][4] = self.format_time(new_end - start)

    def _run_audio_preview(self, start, duration):
        try:
            ffmpeg_bin, _ = self.ensure_ffmpeg()
            tmp_wav = os.path.join(self.temp_dir, "preview_snippet.wav")
            self.preview_temp_file = tmp_wav
            subprocess.run([ffmpeg_bin, "-y", "-v", "error", "-ss", str(start), "-t", str(duration), "-i", self.current_target_file, "-vn", "-ac", "2", "-ar", "44100", tmp_wav], check=True)
            player_cmd = None
            for cmd_name, args in [("paplay", [tmp_wav]), ("aplay", ["-q", tmp_wav]), ("ffplay", ["-nodisp", "-autoexit", "-loglevel", "quiet", tmp_wav])]:
                if shutil.which(cmd_name):
                    player_cmd = [cmd_name, *args]
                    break
            if not player_cmd:
                self.show_error("Aucun lecteur audio CLI (paplay/aplay) détecté.")
                return
            self.preview_process = subprocess.Popen(player_cmd)
            self.preview_process.wait()
        except Exception as e:
            self.show_error(f"Erreur de pré-écoute : {e}")
        finally:
            self.stop_audio_preview()

    # --- IMPORTATION TRACKLIST & POCHETTE & TABLEAU ---
    def on_paste_list_clicked(self, widget):
        if not self.detected_segments:
            return
        dialog = Gtk.Dialog(title="Coller une liste de titres (Tracklist)", transient_for=self, flags=0)
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, "Appliquer", Gtk.ResponseType.OK)
        dialog.set_default_size(450, 350)
        box = dialog.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)
        box.pack_start(Gtk.Label(label=f"Collez la liste des morceaux (1 par ligne — {len(self.detected_segments)} pistes) :", xalign=0), False, False, 0)
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_shadow_type(Gtk.ShadowType.IN)
        box.pack_start(scrolled, True, True, 0)
        textview = Gtk.TextView()
        scrolled.add(textview)
        dialog.show_all()
        if dialog.run() == Gtk.ResponseType.OK:
            buf = textview.get_buffer()
            raw = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
            cleaned = []
            for line in [l.strip() for l in raw.splitlines() if l.strip()]:
                line = re.sub(r"\[?\b\d{1,2}:\d{2}(?::\d{2})?\b\]?", "", line)
                line = re.sub(r"^\d+[\.\-\)\s]+", "", line).strip(" -–—\t")
                if line:
                    cleaned.append(line)
            for idx in range(min(len(cleaned), len(self.detected_segments))):
                s, e, _ = self.detected_segments[idx]
                self.detected_segments[idx] = (s, e, f"{idx+1:02d} - {cleaned[idx]}")
            self._populate_tree(self.detected_segments, self.total_duration)
        dialog.destroy()

    def set_default_cover_icon(self):
        self.img_cover.set_from_icon_name("media-optical", Gtk.IconSize.DIALOG)

    def update_cover_preview(self, image_path):
        GLib.idle_add(self._apply_cover_preview, image_path)

    def _apply_cover_preview(self, image_path):
        if image_path and os.path.isfile(image_path):
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file(image_path)
                side = min(pb.get_width(), pb.get_height())
                sq = pb.new_subpixbuf((pb.get_width() - side) // 2, (pb.get_height() - side) // 2, side, side)
                self.img_cover.set_from_pixbuf(sq.scale_simple(120, 120, GdkPixbuf.InterpType.BILINEAR))
                self.current_cover_path = image_path
                self.btn_clear_cover.set_sensitive(True)
                return
            except Exception:
                pass
        self.current_cover_path = None
        self.set_default_cover_icon()
        self.btn_clear_cover.set_sensitive(False)

    def on_choose_cover_clicked(self, widget):
        dialog = Gtk.FileChooserDialog(title="Choisir une pochette", parent=self, action=Gtk.FileChooserAction.OPEN)
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        if dialog.run() == Gtk.ResponseType.OK:
            self.update_cover_preview(dialog.get_filename())
        dialog.destroy()

    def on_clear_cover_clicked(self, widget):
        self.update_cover_preview(None)

    def on_paste_cover_clicked(self, widget):
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        pixbuf = clipboard.wait_for_image()
        if pixbuf is not None:
            dest_cover = os.path.join(self.temp_dir, "clipboard_cover.png")
            pixbuf.savev(dest_cover, "png", [], [])
            self.update_cover_preview(dest_cover)
        else:
            self.show_error("Aucune image trouvée dans le presse-papiers.\nFaites 'Clic droit > Copier l'image' dans votre navigateur puis réessayez.")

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

    def parse_time(self, time_str):
        parts = [p.strip() for p in time_str.strip().split(":")]
        if not all(p.isdigit() for p in parts) or len(parts) not in (2, 3):
            raise ValueError("Format attendu : MM:SS ou HH:MM:SS")
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(parts[1])
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])

    def on_time_edited(self, widget, path, new_text, col_id):
        idx = int(path)
        start, end, title = self.detected_segments[idx]
        try:
            val = float(self.parse_time(new_text))
        except ValueError as e:
            self.show_error(str(e))
            return
        max_dur = self.total_duration if self.total_duration > 0 else end + 3600.0
        if col_id == 2:
            if val < 0 or val >= end - 1.0:
                self.show_error("Le début doit être inférieur à la fin de la piste.")
                return
            start = val
        elif col_id == 3:
            if val <= start + 1.0 or val > max_dur:
                self.show_error(f"La fin doit être comprise entre le début et {self.format_time(max_dur)}.")
                return
            end = val
        self.detected_segments[idx] = (start, end, title)
        self.liststore[idx][2] = self.format_time(start)
        self.liststore[idx][3] = self.format_time(end)
        self.liststore[idx][4] = self.format_time(end - start)

    def on_split_clicked(self, widget):
        _, paths = self.treeview.get_selection().get_selected_rows()
        if len(paths) != 1:
            return
        idx = int(paths[0].to_string())
        start, end, title = self.detected_segments[idx]
        if (end - start) < 6.0:
            self.show_error("Cette piste est trop courte pour être scindée.")
            return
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
        btn_stop_split = Gtk.Button(label="⏹ Stop")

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
                threading.Thread(target=self._run_audio_preview, args=(p_start, dur), daemon=True).start()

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
                clean_base = re.sub(r"^\d+\s*-\s*", "", title).strip()
                part1 = (start, cut_sec, f"{idx+1:02d} - {clean_base} (Partie 1)")
                part2 = (cut_sec, end, f"{idx+2:02d} - {clean_base} (Partie 2)")
                new_list = self.detected_segments[:idx] + [part1, part2] + self.detected_segments[idx+1:]
                self.detected_segments = self._renumber_segments(new_list)
                self._populate_tree(self.detected_segments, self.total_duration)
                self.set_buttons_sensitive(True)
            except ValueError as err:
                self.show_error(str(err))
        dialog.destroy()

    def on_title_edited(self, widget, path, new_text):
        if new_text.strip():
            idx = int(path)
            s, e, _ = self.detected_segments[idx]
            self.detected_segments[idx] = (s, e, new_text.strip())
            self.liststore[idx][1] = new_text.strip()

    def on_rename_clicked(self, widget):
        _, paths = self.treeview.get_selection().get_selected_rows()
        if len(paths) == 1:
            self.treeview.set_cursor(paths[0], self.treeview.get_column(1), True)

    def on_merge_clicked(self, widget):
        _, paths = self.treeview.get_selection().get_selected_rows()
        indices = sorted([int(p.to_string()) for p in paths])
        if len(indices) < 2:
            return
        f, l = indices[0], indices[-1]
        merged = (self.detected_segments[f][0], self.detected_segments[l][1], self.detected_segments[f][2])
        self.detected_segments = self._renumber_segments(self.detected_segments[:f] + [merged] + self.detected_segments[l+1:])
        self._populate_tree(self.detected_segments, self.total_duration)
        self.set_buttons_sensitive(True)

    def on_tree_key_press(self, widget, event):
        if event.keyval == Gdk.KEY_Delete:
            self.on_delete_clicked(None)
            return True
        return False

    def on_delete_clicked(self, widget):
        _, paths = self.treeview.get_selection().get_selected_rows()
        for idx in sorted([int(p.to_string()) for p in paths], reverse=True):
            del self.detected_segments[idx]
        self.detected_segments = self._renumber_segments(self.detected_segments)
        self._populate_tree(self.detected_segments, self.total_duration)
        self.set_buttons_sensitive(True)

    def _renumber_segments(self, segs):
        out = []
        for i, (s, e, t) in enumerate(segs, 1):
            if re.match(r"^Piste \d+$", t):
                t = f"Piste {i:02d}"
            elif re.match(r"^\d+\s*-\s*", t):
                t = re.sub(r"^\d+\s*-\s*", f"{i:02d} - ", t)
            out.append((s, e, t))
        return out

    def auto_fill_metadata(self, filename):
        base = os.path.splitext(os.path.basename(filename))[0]
        clean = re.sub(r"\s*[\(\[](?:ARTE Concert|Full Concert|Live|HD|4K|Official).*?[\)\]]", "", base, flags=re.IGNORECASE).strip()
        ym = re.search(r"\b(19[5-9]\d|20[0-3]\d)\b", clean)
        year = ym.group(1) if ym else str(datetime.date.today().year)
        artist, album = (clean.split(" - ", 1)[0].strip(), clean.split(" - ", 1)[1].strip()) if " - " in clean else ("", clean)
        GLib.idle_add(lambda: (self.entry_artist.set_text(artist), self.entry_album.set_text(album), self.entry_year.set_text(year)))

    def on_source_toggled(self, widget):
        u = self.rb_url.get_active()
        self.entry_url.set_sensitive(u)
        self.entry_file.set_sensitive(not u)
        self.btn_browse_in.set_sensitive(not u)

    def on_mode_toggled(self, widget):
        self.box_silence_opts.set_sensitive(self.rb_silence.get_active())

    def on_browse_input(self, widget):
        d = Gtk.FileChooserDialog(title="Fichier source", parent=self, action=Gtk.FileChooserAction.OPEN)
        d.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        if d.run() == Gtk.ResponseType.OK:
            self.entry_file.set_text(d.get_filename())
        d.destroy()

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
        self.btn_analyze.set_sensitive(s)
        self.btn_update_yt.set_sensitive(s)
        self.btn_choose_cover.set_sensitive(s)
        self.btn_web_cover.set_sensitive(s)
        self.btn_paste_cover.set_sensitive(s)
        self.btn_extract.set_sensitive(s and has)
        self.btn_paste_list.set_sensitive(s and has)
        self.btn_open_folder.set_sensitive(s and bool(self.last_output_folder))
        if not s:
            for b in (self.btn_rename, self.btn_split, self.btn_merge, self.btn_delete, self.btn_preview_audio, self.btn_preview_end, self.btn_start_minus, self.btn_start_plus, self.btn_end_minus, self.btn_end_plus):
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

    def ensure_ffmpeg(self):
        if os.path.isfile(self.local_ffmpeg) and os.path.isfile(self.local_ffprobe):
            return self.local_ffmpeg, self.local_ffprobe
        if shutil.which("ffmpeg") and shutil.which("ffprobe"):
            return shutil.which("ffmpeg"), shutil.which("ffprobe")
        self.set_progress(pulse=True, status="Téléchargement initial de FFmpeg...")
        arch = "linuxarm64" if "arm" in platform.machine().lower() or "aarch64" in platform.machine().lower() else "linux64"
        arc = f"ffmpeg-master-latest-{arch}-gpl.tar.xz"
        url = "https://github.com" + arc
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
            self.set_progress(1.0, "Moteur de téléchargement mis à jour !", False)
            GLib.idle_add(self.btn_update_yt.hide)
        except Exception as e:
            self.set_progress(0.0, "Erreur lors de la mise à jour", False)
            self.show_error(f"Impossible de mettre à jour le moteur :\n{e}")
        finally:
            self.set_buttons_sensitive(True)

    def get_duration(self, ffprobe_bin, fp):
        res = subprocess.run([ffprobe_bin, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", fp], capture_output=True, text=True)
        return float(res.stdout.strip())

    def download_from_url(self, ytdlp_bin, ffmpeg_bin, url):
        if self.cached_url == url and self.cached_downloaded_file and os.path.isfile(self.cached_downloaded_file):
            return self.cached_downloaded_file
        for f in os.listdir(self.temp_dir):
            os.remove(os.path.join(self.temp_dir, f))
        self.set_progress(0.0, "Téléchargement...", pulse=True)
        cmd = [ytdlp_bin, "--ffmpeg-location", os.path.dirname(ffmpeg_bin), "-f", "bestaudio/best", "--embed-chapters", "--write-thumbnail", "--convert-thumbnails", "jpg", "--no-playlist", "--newline", "-o", os.path.join(self.temp_dir, "%(title)s.%(ext)s"), url]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        for line in p.stdout:
            m = re.search(r"(\d+(?:\.\d+)?)%", line)
            if "[download]" in line and m:
                self.set_progress(float(m.group(1)) / 100.0, line.replace("[download]", "Téléchargement :").strip(), False)
        p.wait()
        if p.returncode != 0:
            GLib.idle_add(self.btn_update_yt.show)
            raise RuntimeError("Échec du téléchargement.\nVérifiez le lien ou cliquez sur 'Réparer le moteur vidéo' en haut à droite.")
        audio_f, thumb_f = None, None
        for f in os.listdir(self.temp_dir):
            fp = os.path.join(self.temp_dir, f)
            if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                thumb_f = fp
            else:
                audio_f = fp
        if thumb_f:
            self.update_cover_preview(thumb_f)
        self.cached_url, self.cached_downloaded_file = url, audio_f
        return audio_f

    def _populate_tree(self, segs, total_dur):
        self.liststore.clear()
        for i, (s, e, t) in enumerate(segs, 1):
            self.liststore.append([f"{i:02d}", t, self.format_time(s), self.format_time(e), self.format_time(e - s)])
        self.lbl_summary.set_markup(f"<span foreground='#2e7d32'><b>{len(segs)} pistes</b> (Total : {self.format_time(total_dur)})</span>" if segs else "<span foreground='#c62828'>Aucune piste</span>")

    def on_analyze_clicked(self, widget):
        self.stop_audio_preview()
        self.detected_segments = []
        self.set_buttons_sensitive(False)
        threading.Thread(target=self.run_analysis, daemon=True).start()

    def run_analysis(self):
        try:
            ffm, ffp = self.ensure_ffmpeg()
            tf = self.download_from_url(self.get_ytdlp_executable(), ffm, self.entry_url.get_text().strip()) if self.rb_url.get_active() else self.entry_file.get_text()
            if self.current_target_file != tf:
                self.auto_fill_metadata(tf)
            self.current_target_file = tf
            tdur = self.get_duration(ffp, tf)
            self.total_duration = tdur
            segs = []
            if self.rb_chapters.get_active():
                self.set_progress(pulse=True, status="Analyse des chapitres...")
                res = subprocess.run([ffp, "-v", "quiet", "-print_format", "json", "-show_chapters", tf], capture_output=True, text=True)
                for i, ch in enumerate(json.loads(res.stdout).get("chapters", []), 1):
                    segs.append((float(ch["start_time"]), float(ch["end_time"]), f"{i:02d} - {ch.get('tags', {}).get('title', f'Piste {i:02d}')}"))
            else:
                th, du, mt = int(self.spin_thresh.get_value()), self.spin_dur.get_value(), float(self.spin_min_track.get_value())
                self.set_progress(pulse=True, status="Détection des silences...")
                res = subprocess.run([ffm, "-i", tf, "-af", f"silencedetect=noise={th}dB:d={du}", "-f", "null", "-"], capture_output=True, text=True)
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
                    segs.append((cuts[i], cuts[i+1], f"Piste {i+1:02d}"))
            self.detected_segments = segs
            GLib.idle_add(self._populate_tree, segs, tdur)
            self.set_progress(1.0, f"Prêt : {len(segs)} pistes détectées.", False)
        except Exception as e:
            self.set_progress(0.0, "Erreur d'analyse", False)
            self.show_error(str(e))
        finally:
            self.set_buttons_sensitive(True)

    def on_extract_clicked(self, widget):
        self.stop_audio_preview()
        self.set_buttons_sensitive(False)
        threading.Thread(target=self.run_extraction, daemon=True).start()

    def run_extraction(self):
        try:
            ffm, _ = self.ensure_ffmpeg()
            fmt = self.combo_fmt.get_active_text()
            artist, album, year = self.entry_artist.get_text().strip(), self.entry_album.get_text().strip(), self.entry_year.get_text().strip()
            if not album:
                album = os.path.splitext(os.path.basename(self.current_target_file))[0]
            out_dir = os.path.join(self.entry_out.get_text(), self.sanitize_filename(f"{artist} - {album}" if artist else album))
            os.makedirs(out_dir, exist_ok=True)
            cov = None
            if self.current_cover_path and os.path.isfile(self.current_cover_path):
                cov = os.path.join(out_dir, "cover.jpg")
                subprocess.run([ffm, "-y", "-v", "error", "-i", self.current_cover_path, "-vf", "crop=min(iw\\,ih):min(iw\\,ih),scale=800:800", cov], check=True)
            cargs = {"mp3": ["-c:a", "libmp3lame", "-q:a", "2"], "flac": ["-c:a", "flac"], "m4a": ["-c:a", "aac", "-b:a", "256k"], "opus": ["-c:a", "libopus", "-b:a", "192k"]}[fmt]
            tot = len(self.detected_segments)
            for i, (s, e, title) in enumerate(self.detected_segments, 1):
                self.set_progress((i - 1) / tot, f"Extraction ({i}/{tot}) : {title}.{fmt}", False)
                af = []
                if self.chk_norm.get_active():
                    af.append("loudnorm=I=-16:TP=-1.5:LRA=11")
                if self.chk_fade.get_active() and (e - s) > 2.0:
                    af.append(f"afade=t=in:st=0:d=0.5,afade=t=out:st={max(0.0, e - s - 0.5):.3f}:d=0.5")
                af_args = ["-af", ",".join(af)] if af else []
                clean_t = re.sub(r"^\d+\s*-\s*", "", title).strip()
                meta = ["-metadata", f"title={clean_t}", "-metadata", f"album={album}", "-metadata", f"track={i}/{tot}"]
                if artist:
                    meta.extend(["-metadata", f"artist={artist}", "-metadata", f"album_artist={artist}"])
                if year:
                    meta.extend(["-metadata", f"date={year}"])
                out_f = os.path.join(out_dir, f"{self.sanitize_filename(title)}.{fmt}")
                if cov and fmt in ("mp3", "m4a", "flac"):
                    cmd = [ffm, "-y", "-v", "error", "-ss", str(s), "-to", str(e), "-i", self.current_target_file, "-i", cov, "-map", "0:a", "-map", "1:v", "-c:v", "mjpeg", "-disposition:v", "attached_pic", "-id3v2_version", "3", *af_args, *meta, *cargs, out_f]
                else:
                    cmd = [ffm, "-y", "-v", "error", "-ss", str(s), "-to", str(e), "-i", self.current_target_file, "-vn", *af_args, *meta, *cargs, out_f]
                subprocess.run(cmd, check=True)
            self.last_output_folder = out_dir
            self.set_progress(1.0, f"Terminé ! {tot} pistes extraites.", False)
            GLib.idle_add(self._dlg, Gtk.MessageType.INFO, "Extraction terminée", f"{tot} pistes enregistrées dans :\n{out_dir}")
        except Exception as e:
            self.set_progress(0.0, "Erreur", False)
            self.show_error(str(e))
        finally:
            self.set_buttons_sensitive(True)

if __name__ == "__main__":
    win = ConcertSplitterWindow()
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    Gtk.main()
