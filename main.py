# -*- coding: utf-8 -*-
"""
Video Downloader (Kivy + yt-dlp)

Mode pemakaian:
    python main.py                    -> GUI Kivy (Termux+X11 / desktop / APK)
    python main.py --cli URL [-f mp4|audio]  -> tanpa GUI (tes cepat di Termux)
    python main.py --selftest         -> tes regex pengekstrak URL

Catatan desain:
  * Semua import Kivy dan pyjnius dilakukan "malas" / dibungkus try-except,
    sehingga logika inti (regex, folder simpan, worker yt-dlp) bisa dites
    di Termux tanpa Kivy sekalipun.
  * Tidak memakai ffmpeg: video = single file progresif (<=720p),
    audio = stream M4A asli (tanpa konversi).
"""
import os
import re
import sys
import ssl
import threading
import traceback

APP_FOLDER = "VideoDownloader"
PUBLIC_DOWNLOAD = "/storage/emulated/0/Download"


# ----------------------------------------------------------------------------
# Deteksi platform (aman di Termux & APK)
# ----------------------------------------------------------------------------
def is_android():
    """True hanya di dalam APK (python-for-android), bukan di Termux."""
    try:
        from kivy.utils import platform
        return platform == "android"
    except Exception:
        return "ANDROID_ARGUMENT" in os.environ  # variabel khas p4a


ANDROID = is_android()

# Sertifikat CA untuk HTTPS (penting di Android, tidak ada CA store sistem
# yang terbaca oleh OpenSSL bawaan p4a).
try:
    import certifi
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    os.environ.setdefault("REQUESTS_CA_BUNDLE", certifi.where())
except Exception:
    pass


# ----------------------------------------------------------------------------
# 1. Pengekstrak URL dari teks share (judul + caption + link)
# ----------------------------------------------------------------------------
_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"'`]+", re.IGNORECASE)
_TRAILING = ".,;:!?)]}>'\"”’…"


def extract_url(text):
    """Ambil URL pertama yang valid dari teks bebas. Return '' jika tidak ada.

    Contoh:
        'Lucu banget 😂 https://vt.tiktok.com/ZS8abc/ #fyp' -> 'https://vt.tiktok.com/ZS8abc/'
    """
    if not text:
        return ""
    for m in _URL_RE.finditer(text):
        url = m.group(0).rstrip(_TRAILING)
        if url.lower().startswith("www."):
            url = "https://" + url
        # validasi minimal: ada host berisi titik
        host = re.sub(r"^https?://", "", url, flags=re.I).split("/")[0].split("?")[0]
        if "." in host and len(host) > 3:
            return url
    return ""


# ----------------------------------------------------------------------------
# 2. Folder penyimpanan (public Download -> fallback)
# ----------------------------------------------------------------------------
def _writable(path):
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".probe")
        with open(probe, "w") as f:
            f.write("1")
        os.remove(probe)
        return True
    except Exception:
        return False


def get_download_dir():
    """Urutan: folder publik Android -> folder app (external files) ->
    ~/storage/downloads (Termux) -> ~/Download -> folder kerja."""
    candidates = []
    if ANDROID:
        candidates.append(os.path.join(PUBLIC_DOWNLOAD, APP_FOLDER))
        try:
            from jnius import autoclass
            Env = autoclass("android.os.Environment")
            pub = Env.getExternalStoragePublicDirectory(Env.DIRECTORY_DOWNLOADS).getAbsolutePath()
            candidates.append(os.path.join(pub, APP_FOLDER))
        except Exception:
            pass
        try:
            from jnius import autoclass
            act = autoclass("org.kivy.android.PythonActivity").mActivity
            ext = act.getExternalFilesDir(None)
            if ext is not None:
                candidates.append(os.path.join(ext.getAbsolutePath(), APP_FOLDER))
        except Exception:
            pass
    else:
        home = os.path.expanduser("~")
        candidates += [
            os.path.join(PUBLIC_DOWNLOAD, APP_FOLDER),            # Termux + termux-setup-storage
            os.path.join(home, "storage", "downloads", APP_FOLDER),
            os.path.join(home, "Download", APP_FOLDER),
        ]
    candidates.append(os.path.join(os.getcwd(), "downloads"))
    for c in candidates:
        if _writable(c):
            return c
    return os.getcwd()


def media_scan(path):
    """Beritahu galeri/Files agar file baru langsung muncul (hanya Android)."""
    if not ANDROID:
        return
    try:
        from jnius import autoclass
        act = autoclass("org.kivy.android.PythonActivity").mActivity
        MSC = autoclass("android.media.MediaScannerConnection")
        MSC.scanFile(act, [path], None, None)
    except Exception:
        pass


# ----------------------------------------------------------------------------
# 3. Worker yt-dlp (dipanggil dari background thread)
# ----------------------------------------------------------------------------
FORMATS = {
    # label -> (format selector, ekstensi preferensi)
    "Video MP4 (720p, satu file)": "best[ext=mp4][height<=720]/best[height<=720]/best[ext=mp4]/best",
    "Audio saja (M4A)": "bestaudio[ext=m4a]/bestaudio/best",
}


def run_download(url, fmt_label, out_dir, on_info, on_progress, on_done, on_error):
    """Blocking. Panggil di thread. Semua callback dipanggil dari thread ini,
    pemanggil bertanggung jawab memindahkannya ke main thread (Clock)."""
    try:
        import yt_dlp
    except Exception as e:  # pragma: no cover
        on_error("yt-dlp belum terpasang: %s" % e)
        return

    final_path = {"p": None, "titled": False}

    def hook(d):
        st = d.get("status")
        if not final_path["titled"]:
            title = (d.get("info_dict") or {}).get("title")
            if title:
                final_path["titled"] = True
                on_info(title)
        if st == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            pct = (done * 100.0 / total) if total else 0.0
            speed = d.get("speed")
            eta = d.get("eta")
            extra = ""
            if speed:
                extra += " • %.1f MB/s" % (speed / 1048576.0)
            if eta is not None:
                extra += " • sisa %ds" % eta
            on_progress(pct, "Mengunduh... %.0f%%%s" % (pct, extra))
        elif st == "finished":
            final_path["p"] = d.get("filename")
            on_progress(100.0, "Menyelesaikan file...")

    opts = {
        "format": FORMATS.get(fmt_label) or list(FORMATS.values())[0],
        "outtmpl": os.path.join(out_dir, "%(title).80B [%(id)s].%(ext)s"),
        "noplaylist": True,
        "restrictfilenames": False,
        "windowsfilenames": True,       # buang karakter terlarang
        "progress_hooks": [hook],
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "cachedir": False,              # hindari tulis cache di path tak writable
        "retries": 5,
        "fragment_retries": 5,
        "socket_timeout": 30,
        "concurrent_fragment_downloads": 1,
        "http_headers": {
            "User-Agent": ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36"),
        },
    }

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            on_progress(0, "Mengambil info video...")
            ydl.download([url])  # satu kali ekstraksi; judul dikirim dari hook
        path = final_path["p"]
        if path and os.path.exists(path):
            media_scan(path)
        on_done(path or out_dir)
    except Exception as e:
        msg = str(e)
        msg = re.sub(r"\x1b\[[0-9;]*m", "", msg)  # buang kode warna ANSI
        if "Unsupported URL" in msg:
            msg = "URL tidak didukung."
        elif "Private" in msg or "login" in msg.lower():
            msg = "Video privat / butuh login:\n" + msg
        elif "HTTP Error 403" in msg:
            msg = "Akses ditolak (403). Coba perbarui yt-dlp.\n" + msg
        on_error(msg[:400])
        traceback.print_exc()


# ----------------------------------------------------------------------------
# 4. Izin storage & penangkap share intent (Android saja)
# ----------------------------------------------------------------------------
def request_storage_permissions():
    """Minta izin runtime. Di Android 11+ arahkan ke 'All files access'
    sekali (jika belum diberikan). Aman dipanggil di Termux (no-op)."""
    if not ANDROID:
        return
    try:
        from android.permissions import request_permissions, Permission
        request_permissions([Permission.READ_EXTERNAL_STORAGE,
                             Permission.WRITE_EXTERNAL_STORAGE])
    except Exception:
        traceback.print_exc()
    try:
        from jnius import autoclass
        sdk = autoclass("android.os.Build$VERSION").SDK_INT
        Env = autoclass("android.os.Environment")
        if sdk >= 30 and not Env.isExternalStorageManager():
            Intent = autoclass("android.content.Intent")
            Settings = autoclass("android.provider.Settings")
            Uri = autoclass("android.net.Uri")
            act = autoclass("org.kivy.android.PythonActivity").mActivity
            intent = Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                            Uri.parse("package:" + act.getPackageName()))
            act.startActivity(intent)
    except Exception:
        traceback.print_exc()


def read_share_intent(intent=None):
    """Baca teks dari intent ACTION_SEND. Return '' jika bukan share."""
    if not ANDROID:
        return ""
    try:
        from jnius import autoclass
        Intent = autoclass("android.content.Intent")
        if intent is None:
            intent = autoclass("org.kivy.android.PythonActivity").mActivity.getIntent()
        if intent is None:
            return ""
        action = intent.getAction()
        if action == Intent.ACTION_SEND:
            text = intent.getStringExtra(Intent.EXTRA_TEXT) or ""
            if not extract_url(text):
                text = (intent.getStringExtra(Intent.EXTRA_SUBJECT) or "") + " " + text
            return text
        if action == Intent.ACTION_VIEW:
            data = intent.getDataString()
            return data or ""
    except Exception:
        traceback.print_exc()
    return ""


def read_clipboard():
    """Baca clipboard: Kivy -> termux-clipboard-get -> ''."""
    try:
        from kivy.core.clipboard import Clipboard
        t = Clipboard.paste()
        if t:
            return t
    except Exception:
        pass
    try:
        import subprocess
        return subprocess.run(["termux-clipboard-get"], capture_output=True,
                              text=True, timeout=5).stdout
    except Exception:
        return ""



# ----------------------------------------------------------------------------
# Info aplikasi & pengaturan tersimpan
# ----------------------------------------------------------------------------
APP_NAME = "Video Downloader"
APP_VERSION = "1.0.0"
APP_AUTHOR = "Lyuze aka K"

_DEFAULT_SETTINGS = {"auto_start": True, "format": None}


def _settings_path():
    if ANDROID:
        try:
            from jnius import autoclass
            act = autoclass("org.kivy.android.PythonActivity").mActivity
            return os.path.join(act.getFilesDir().getAbsolutePath(), "settings.json")
        except Exception:
            pass
    return os.path.join(os.path.expanduser("~"), ".videodownloader_settings.json")


def load_settings():
    import json
    data = dict(_DEFAULT_SETTINGS)
    try:
        with open(_settings_path(), encoding="utf-8") as f:
            data.update(json.load(f))
    except Exception:
        pass
    return data


def save_settings(data):
    import json
    try:
        with open(_settings_path(), "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        traceback.print_exc()


# ----------------------------------------------------------------------------
# 5. GUI Kivy
# ----------------------------------------------------------------------------
KV = """
#:import dp kivy.metrics.dp

<Card@BoxLayout>:
    orientation: 'vertical'
    padding: dp(12)
    spacing: dp(6)
    size_hint_y: None
    height: self.minimum_height
    canvas.before:
        Color:
            rgba: 0.14, 0.15, 0.19, 1
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(12)]

<WrapLabel@Label>:
    size_hint_y: None
    text_size: self.width, None
    height: self.texture_size[1]
    halign: 'left'
    valign: 'middle'

<RootUI>:
    orientation: 'vertical'
    padding: dp(16)
    spacing: dp(12)

    BoxLayout:
        size_hint_y: None
        height: dp(48)
        spacing: dp(8)
        Label:
            text: 'Video Downloader'
            font_size: '24sp'
            bold: True
            halign: 'left'
            text_size: self.size
            valign: 'middle'
        Button:
            id: menu_btn
            text: 'Menu'
            size_hint_x: None
            width: dp(80)
            background_normal: ''
            background_color: 0.22, 0.25, 0.33, 1
            on_release: root.open_menu(self)

    TextInput:
        id: url_input
        hint_text: 'Tempel link video (YouTube, TikTok, IG, FB, X, ...)'
        multiline: False
        size_hint_y: None
        height: dp(48)
        padding: dp(12), dp(14)
        write_tab: False
        background_color: 0.14, 0.15, 0.19, 1
        foreground_color: 1, 1, 1, 1
        hint_text_color: 0.55, 0.57, 0.62, 1
        cursor_color: 0.3, 0.7, 1, 1
        on_text_validate: root.start_download()

    BoxLayout:
        size_hint_y: None
        height: dp(48)
        spacing: dp(10)
        Button:
            text: 'Paste'
            background_normal: ''
            background_color: 0.22, 0.25, 0.33, 1
            on_release: root.paste()
        Button:
            text: 'Hapus'
            size_hint_x: 0.6
            background_normal: ''
            background_color: 0.22, 0.25, 0.33, 1
            on_release: root.clear()

    Spinner:
        id: fmt
        text: root.format_default
        values: root.format_values
        size_hint_y: None
        height: dp(48)
        background_normal: ''
        background_color: 0.22, 0.25, 0.33, 1

    Button:
        id: dl_btn
        text: 'Download'
        bold: True
        font_size: '18sp'
        size_hint_y: None
        height: dp(54)
        background_normal: ''
        background_disabled_normal: ''
        background_color: (0.13, 0.55, 0.95, 1) if not self.disabled else (0.25, 0.3, 0.38, 1)
        on_release: root.start_download()

    Card:
        WrapLabel:
            id: title_lbl
            text: root.video_title
            bold: True
            font_size: '16sp'
        ProgressBar:
            id: pbar
            max: 100
            value: root.progress
            size_hint_y: None
            height: dp(10)
        WrapLabel:
            id: status_lbl
            text: root.status
            font_size: '14sp'
            color: root.status_color

    WrapLabel:
        text: 'Lokasi: ' + root.save_dir
        font_size: '12sp'
        color: 0.6, 0.62, 0.68, 1

    Widget:
"""


def run_gui():
    from kivy.app import App
    from kivy.clock import Clock
    from kivy.core.window import Window
    from kivy.lang import Builder
    from kivy.metrics import dp
    from kivy.properties import BooleanProperty, ListProperty, NumericProperty, StringProperty
    from kivy.uix.boxlayout import BoxLayout

    Window.clearcolor = (0.07, 0.08, 0.1, 1)
    try:
        Window.softinput_mode = "below_target"
    except Exception:
        pass

    class RootUI(BoxLayout):
        format_values = ListProperty(list(FORMATS.keys()))
        format_default = StringProperty(list(FORMATS.keys())[0])
        video_title = StringProperty("Belum ada video")
        status = StringProperty("Siap. Tempel link atau share dari aplikasi lain.")
        status_color = ListProperty([0.8, 0.82, 0.88, 1])
        progress = NumericProperty(0)
        auto_start = BooleanProperty(True)
        save_dir = StringProperty("-")

        busy = False
        settings = {}

        # ---- menu / opsi / about ----
        def open_menu(self, anchor):
            from kivy.uix.button import Button
            from kivy.uix.dropdown import DropDown
            dd = DropDown(auto_width=False, width=dp(200))
            items = [("Opsi", self.show_options), ("Tentang (About)", self.show_about),
                     ("Keluar", self.quit_app)]
            for label, fn in items:
                b = Button(text=label, size_hint_y=None, height=dp(48),
                           background_normal="", background_color=(0.18, 0.2, 0.27, 1))
                b.bind(on_release=lambda _b, f=fn: (dd.dismiss(), Clock.schedule_once(lambda dt: f(), 0.05)))
                dd.add_widget(b)
            dd.open(anchor)

        def _popup(self, title, content, height):
            from kivy.uix.popup import Popup
            pop = Popup(title=title, content=content, size_hint=(0.9, None), height=height,
                        auto_dismiss=True, separator_color=(0.13, 0.55, 0.95, 1))
            pop.open()
            return pop

        def show_options(self):
            from kivy.uix.boxlayout import BoxLayout as BL
            from kivy.uix.button import Button
            from kivy.uix.checkbox import CheckBox
            from kivy.uix.label import Label
            from kivy.uix.spinner import Spinner

            box = BL(orientation="vertical", padding=dp(12), spacing=dp(10))
            row = BL(size_hint_y=None, height=dp(40), spacing=dp(8))
            cb = CheckBox(active=self.auto_start, size_hint_x=None, width=dp(40))
            cb.bind(active=lambda _c, v: self.set_auto_start(v))
            lbl = Label(text="Auto-download saat link di-share", halign="left", valign="middle")
            lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            row.add_widget(cb)
            row.add_widget(lbl)
            box.add_widget(row)

            box.add_widget(Label(text="Format default:", size_hint_y=None, height=dp(24),
                                 halign="left", valign="middle"))
            sp = Spinner(text=self.ids.fmt.text, values=self.format_values,
                         size_hint_y=None, height=dp(44), background_normal="",
                         background_color=(0.22, 0.25, 0.33, 1))
            sp.bind(text=lambda _s, v: self.set_default_format(v))
            box.add_widget(sp)

            path = Label(text="Lokasi simpan:\n" + str(get_download_dir()), font_size="12sp",
                         halign="left", valign="middle", color=(0.6, 0.62, 0.68, 1))
            path.bind(size=lambda w, s: setattr(w, "text_size", s))
            box.add_widget(path)

            close = Button(text="Tutup", size_hint_y=None, height=dp(44), background_normal="",
                           background_color=(0.13, 0.55, 0.95, 1))
            box.add_widget(close)
            pop = self._popup("Opsi", box, dp(360))
            close.bind(on_release=lambda *_: pop.dismiss())

        def set_auto_start(self, value):
            self.auto_start = bool(value)
            self.settings["auto_start"] = self.auto_start
            save_settings(self.settings)

        def set_default_format(self, value):
            self.ids.fmt.text = value
            self.settings["format"] = value
            save_settings(self.settings)

        def show_about(self):
            from kivy.uix.boxlayout import BoxLayout as BL
            from kivy.uix.button import Button
            from kivy.uix.label import Label

            box = BL(orientation="vertical", padding=dp(14), spacing=dp(8))
            txt = Label(
                markup=True, halign="center", valign="middle",
                text=("[size=22sp][b]%s[/b][/size]\n"
                      "Versi %s\n\n"
                      "[b]This app by %s[/b]\n\n"
                      "Pengunduh video & audio dari YouTube, TikTok, Instagram, Facebook, "
                      "X/Twitter dan situs lain yang didukung yt-dlp.\n\n"
                      "Dibangun dengan Python, Kivy & yt-dlp.\n"
                      "Gunakan hanya untuk konten yang Anda berhak unduh.")
                     % (APP_NAME, APP_VERSION, APP_AUTHOR))
            txt.bind(size=lambda w, s: setattr(w, "text_size", s))
            box.add_widget(txt)
            close = Button(text="Tutup", size_hint_y=None, height=dp(44), background_normal="",
                           background_color=(0.13, 0.55, 0.95, 1))
            box.add_widget(close)
            pop = self._popup("Tentang", box, dp(440))
            close.bind(on_release=lambda *_: pop.dismiss())

        def quit_app(self):
            App.get_running_app().stop()

        # ---- aksi UI ----
        def paste(self):
            self.set_text(read_clipboard())

        def clear(self):
            self.ids.url_input.text = ""

        def set_text(self, text):
            """Isi kolom input dengan URL bersih hasil ekstraksi."""
            url = extract_url(text)
            if url:
                self.ids.url_input.text = url
                self.set_status("Link terdeteksi. Tekan Download.", "info")
            elif text and text.strip():
                self.ids.url_input.text = text.strip()
                self.set_status("Tidak ditemukan link valid di teks.", "error")

        def set_status(self, msg, kind="info"):
            self.status = msg
            self.status_color = {
                "info": [0.8, 0.82, 0.88, 1],
                "ok": [0.35, 0.85, 0.5, 1],
                "error": [1, 0.45, 0.45, 1],
            }.get(kind, [1, 1, 1, 1])

        def start_download(self):
            if self.busy:
                return
            url = extract_url(self.ids.url_input.text)
            if not url:
                self.set_status("Masukkan link yang valid (http/https).", "error")
                return
            self.ids.url_input.text = url
            out_dir = get_download_dir()
            self.save_dir = out_dir
            self.busy = True
            self.ids.dl_btn.disabled = True
            self.ids.dl_btn.text = "Sedang mengunduh..."
            self.progress = 0
            self.video_title = "Mengambil info..."
            self.set_status("Menghubungi server...", "info")
            fmt = self.ids.fmt.text
            threading.Thread(target=self._worker, args=(url, fmt, out_dir),
                             daemon=True).start()

        # ---- thread worker -> UI lewat Clock ----
        def _worker(self, url, fmt, out_dir):
            ui = lambda fn: Clock.schedule_once(lambda dt: fn(), 0)
            run_download(
                url, fmt, out_dir,
                on_info=lambda t: ui(lambda: setattr(self, "video_title", t)),
                on_progress=lambda p, m: ui(lambda: self._on_progress(p, m)),
                on_done=lambda p: ui(lambda: self._on_done(p)),
                on_error=lambda m: ui(lambda: self._on_error(m)),
            )

        def _on_progress(self, pct, msg):
            self.progress = pct
            self.set_status(msg, "info")

        def _finish(self):
            self.busy = False
            self.ids.dl_btn.disabled = False
            self.ids.dl_btn.text = "Download"

        def _on_done(self, path):
            self.progress = 100
            self.set_status("Selesai ✔ Tersimpan di:\n" + str(path), "ok")
            self._finish()

        def _on_error(self, msg):
            self.set_status("Gagal: " + msg, "error")
            self._finish()

    class VideoDownloaderApp(App):
        title = APP_NAME
        _last_share = ""

        def build(self):
            Builder.load_string(KV)
            self.root_ui = RootUI()
            self.root_ui.settings = load_settings()
            self.root_ui.auto_start = bool(self.root_ui.settings.get("auto_start", True))
            fmt = self.root_ui.settings.get("format")
            if fmt in FORMATS:
                self.root_ui.ids.fmt.text = fmt
            self.root_ui.save_dir = get_download_dir()
            return self.root_ui

        def on_start(self):
            if ANDROID:
                request_storage_permissions()
                try:
                    from android import activity
                    activity.bind(on_new_intent=self.on_new_intent)
                except Exception:
                    traceback.print_exc()
                # Intent yang membuka app (share saat app belum jalan)
                Clock.schedule_once(lambda dt: self.handle_intent(None), 0.5)
            else:
                # Termux/desktop: terima URL dari argumen: python main.py "<teks/link>"
                args = [a for a in sys.argv[1:] if not a.startswith("-")]
                if args:
                    Clock.schedule_once(lambda dt: self.root_ui.set_text(" ".join(args)), 0.3)
                    if "--auto" in sys.argv:
                        Clock.schedule_once(lambda dt: self.root_ui.start_download(), 0.6)

        def on_new_intent(self, intent):
            # Dipanggil dari thread Android -> pindah ke main thread Kivy
            Clock.schedule_once(lambda dt: self.handle_intent(intent), 0)

        def handle_intent(self, intent):
            text = read_share_intent(intent)
            if text and text != self._last_share:
                self._last_share = text
                self.root_ui.set_text(text)
                # Autostart: link dari Share langsung diunduh
                if self.root_ui.auto_start and extract_url(text):
                    Clock.schedule_once(lambda dt: self.root_ui.start_download(), 0.3)

        def on_resume(self):
            # Setelah user kembali dari layar izin "All files access"
            self.root_ui.save_dir = get_download_dir()
            return True

        def on_pause(self):
            return True  # jaga app tetap hidup saat ditinggal (unduhan lanjut)

    VideoDownloaderApp().run()


# ----------------------------------------------------------------------------
# 6. CLI / selftest (tanpa Kivy)
# ----------------------------------------------------------------------------
def selftest():
    cases = {
        "Lucu banget 😂 https://vt.tiktok.com/ZS8abc/ #fyp": "https://vt.tiktok.com/ZS8abc/",
        "Tonton: https://youtu.be/dQw4w9WgXcQ?si=abc.": "https://youtu.be/dQw4w9WgXcQ?si=abc",
        "(https://www.instagram.com/reel/Cxyz123/?igsh=1)": "https://www.instagram.com/reel/Cxyz123/?igsh=1",
        "www.facebook.com/watch?v=123": "https://www.facebook.com/watch?v=123",
        "https://x.com/user/status/1\nhttps://b.com": "https://x.com/user/status/1",
        "tanpa link di sini": "",
        "": "",
    }
    ok = True
    for src, exp in cases.items():
        got = extract_url(src)
        flag = "OK " if got == exp else "FAIL"
        ok &= got == exp
        print(flag, repr(src), "->", repr(got))
    print("Download dir:", get_download_dir())
    print("SSL:", ssl.OPENSSL_VERSION)
    sys.exit(0 if ok else 1)


def cli(argv):
    fmt_label = list(FORMATS.keys())[0]
    text = []
    i = 0
    while i < len(argv):
        if argv[i] in ("-f", "--format") and i + 1 < len(argv):
            fmt_label = list(FORMATS.keys())[1 if argv[i + 1].lower().startswith(("a", "m4a", "mp3")) else 0]
            i += 2
            continue
        text.append(argv[i])
        i += 1
    url = extract_url(" ".join(text))
    if not url:
        print("URL tidak ditemukan.")
        sys.exit(2)
    out = get_download_dir()
    print("URL   :", url)
    print("Format:", fmt_label)
    print("Simpan:", out)
    res = {"err": None}
    run_download(
        url, fmt_label, out,
        on_info=lambda t: print("Judul :", t),
        on_progress=lambda p, m: print("\r%s" % m, end="", flush=True),
        on_done=lambda p: print("\nSelesai:", p),
        on_error=lambda m: (print("\nGAGAL:", m), res.update(err=m)),
    )
    sys.exit(1 if res["err"] else 0)


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    elif "--cli" in sys.argv:
        cli([a for a in sys.argv[1:] if a != "--cli"])
    else:
        run_gui()
