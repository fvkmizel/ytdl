# ===========================================================================
# COLAB ONE-CELL BUILD: tempel SELURUH isi file ini ke 1 sel Google Colab, Run.
# Alur: install dependensi -> upload 3 file -> buildozer build -> unduh APK.
# Jika main.py, intent_filter.xml, buildozer.spec sudah ada di /content/vd,
# langkah upload dilewati.
# ===========================================================================
import glob
import os
import shutil
import subprocess
import sys

WORK = "/content/vd"
NEEDED = ["main.py", "intent_filter.xml", "buildozer.spec"]


def sh(cmd, check=True, cwd=None):
    print("\n$", cmd, flush=True)
    p = subprocess.Popen(cmd, shell=True, cwd=cwd, executable="/bin/bash",
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in p.stdout:
        print(line, end="")
    p.wait()
    if check and p.returncode != 0:
        raise SystemExit("GAGAL (exit %d): %s" % (p.returncode, cmd))
    return p.returncode


# 1. Dependensi sistem + buildozer
sh("sudo apt-get update -qq")
sh("sudo apt-get install -y -qq git zip unzip openjdk-17-jdk python3-pip autoconf libtool "
   "pkg-config zlib1g-dev libncurses5-dev libncursesw5-dev cmake libffi-dev libssl-dev "
   "libltdl-dev build-essential ccache")
sh("sudo apt-get install -y -qq libtinfo5 || true", check=False)
sh('pip install -q --upgrade buildozer "cython<3" virtualenv setuptools')
os.environ["JAVA_HOME"] = "/usr/lib/jvm/java-17-openjdk-amd64"
os.environ["PATH"] = os.environ["JAVA_HOME"] + "/bin:" + os.environ["PATH"]
os.environ["BUILDOZER_WARN_ON_ROOT"] = "0"
os.environ["PIP_NO_INPUT"] = "1"

# 2. File proyek
os.makedirs(WORK, exist_ok=True)
missing = [f for f in NEEDED if not os.path.exists(os.path.join(WORK, f))]
if missing:
    from google.colab import files
    print("Upload file ini:", missing)
    for name in files.upload():
        base = os.path.basename(name)
        # Colab menambah " (1)" bila nama duplikat -> rapikan
        clean = base
        for n in NEEDED:
            stem, ext = os.path.splitext(n)
            if base.startswith(stem) and base.endswith(ext):
                clean = n
        shutil.move(name, os.path.join(WORK, clean))
still = [f for f in NEEDED if not os.path.exists(os.path.join(WORK, f))]
if still:
    raise SystemExit("File belum lengkap: %s" % still)

# 3. Build (20-40 menit pertama kali)
sh("yes | buildozer -v android debug 2>&1 | tee build.log", check=False, cwd=WORK)
apks = sorted(glob.glob(WORK + "/bin/*.apk"))
if not apks:
    print("\nBuild gagal. Lihat /content/vd/build.log (40 baris terakhir) untuk penyebabnya.")
    raise SystemExit(1)

# 4. Unduh APK
print("\nAPK:", apks[-1])
from google.colab import files
files.download(apks[-1])
