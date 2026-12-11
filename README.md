# Video Downloader (Kivy + yt-dlp)

File: `main.py`, `intent_filter.xml`, `buildozer.spec` (taruh satu folder).

## Tes di Termux

```bash
pkg update -y && pkg install -y python
pip install yt-dlp certifi
termux-setup-storage            # izinkan akses storage (sekali)
pkg install -y termux-api       # opsional: clipboard (+ app Termux:API)

python main.py --selftest                       # tes regex URL + folder simpan
python main.py --cli "Lucu https://youtu.be/dQw4w9WgXcQ #fyp"       # video 720p
python main.py --cli -f audio "https://youtu.be/dQw4w9WgXcQ"        # audio M4A
```

GUI Kivy di Termux (opsional, butuh Termux:X11):

```bash
pkg install -y x11-repo && pkg install -y termux-x11-nightly
pip install kivy            # bisa lama / butuh compile; jika gagal, uji GUI lewat APK
termux-x11 :0 &  DISPLAY=:0 python main.py "https://vt.tiktok.com/xxxx/"
```

## Build APK di Google Colab

```python
# Sel 1 - dependensi sistem
!sudo apt-get update -qq
!sudo apt-get install -y -qq git zip unzip openjdk-17-jdk python3-pip autoconf libtool \
    pkg-config zlib1g-dev libncurses5-dev libncursesw5-dev libtinfo5 cmake libffi-dev libssl-dev
!pip install -q --upgrade buildozer "cython<3" virtualenv setuptools

# Sel 2 - upload main.py, intent_filter.xml, buildozer.spec ke /content/vd
!mkdir -p /content/vd
from google.colab import files
up = files.upload()           # pilih 3 file
import shutil
for n in up: shutil.move(n, f"/content/vd/{n}")

# Sel 3 - build (pertama kali 20-40 menit)
%cd /content/vd
!yes | buildozer -v android debug

# Sel 4 - unduh APK
import glob; from google.colab import files
files.download(glob.glob("/content/vd/bin/*.apk")[0])
```

Jika build gagal: `!buildozer android clean` lalu ulangi. Perbarui yt-dlp
dengan rebuild (`pip` mengambil versi terbaru saat build) bila situs berubah.

## Catatan
- Android 11+: saat pertama dibuka app mengarahkan ke "All files access"; jika
  ditolak, file otomatis disimpan di `Android/data/org.vdl.videodownloader/files/VideoDownloader`.
- Tanpa ffmpeg: video = file tunggal progresif ≤720p; audio = M4A asli (tanpa konversi MP3).
  Sebagian situs (mis. YouTube) hanya punya MP4 progresif sampai 360p/720p; itu normal.
- Instagram/Facebook privat atau butuh login tidak bisa diunduh tanpa cookies.
