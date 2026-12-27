"""Controlla perche' non compaiono le anteprime di foto e video.

Legge soltanto: non modifica foto, indice o cache. Scrive un'immagine di
prova nella cartella temporanea. Ogni riga esce subito, cosi' se un passo
si blocca si vede quale.
"""

import functools
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

print = functools.partial(print, flush=True)

NAS_ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else r"\\FS6706T-EC49\Picasa - Foto")
PROGRAM = Path.home() / "PicasaFotoViewer"
DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PicasaFotoViewer"
SERVER = "http://127.0.0.1:8765"


def step(label, action):
    """Esegue un controllo e ne stampa esito e durata."""
    print(f"- {label}...")
    start = time.time()
    try:
        result = action()
    except urllib.error.HTTPError as exc:
        result = f"ERRORE {exc.code}"
    except Exception as exc:
        result = f"ERRORE {type(exc).__name__}: {exc}"
    print(f"  {result}  ({time.time() - start:.1f} s)")


def installed_version():
    for line in (PROGRAM / "app.py").read_text(encoding="utf-8").splitlines():
        if line.startswith("APP_VERSION"):
            return line.split('"')[1]
    return "?"


def ask(path, timeout=15):
    with urllib.request.urlopen(SERVER + path, timeout=timeout) as resp:
        return resp.read()


def find_in_index(name, suffix):
    """La foto con quel nome, altrimenti una qualsiasi senza anteprima."""
    conn = sqlite3.connect(DATA / "index.db", timeout=10)
    row = conn.execute("SELECT path FROM photos WHERE name = ? LIMIT 1", (name,)).fetchone()
    if not row:
        rows = conn.execute(
            "SELECT path FROM photos WHERE lower(name) LIKE ? ORDER BY rowid DESC LIMIT 2000",
            ("%" + suffix,),
        )
        row = next((r for r in rows if not (DATA / "thumb_cache" / (r[0] + ".thumb.jpg")).is_file()), None)
    conn.close()
    return row[0] if row else None


def find_ffmpeg():
    found = [shutil.which("ffmpeg")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        winget = Path(local) / "Microsoft" / "WinGet"
        found.append(str(winget / "Links" / "ffmpeg.exe"))
        found += [str(p) for p in winget.glob("Packages/Gyan.FFmpeg*/**/ffmpeg.exe")]
    return [f for f in found if f and Path(f).exists()]


def test_video(ffmpeg, source):
    target = Path(tempfile.gettempdir()) / "diagnosi.jpg"
    # Come fa il programma: prima dal secondo 1, poi dall'inizio (video brevi).
    for seek in (["-ss", "1"], []):
        target.unlink(missing_ok=True)
        run = subprocess.run(
            [ffmpeg, "-nostdin", "-y", *seek, "-i", str(source), "-frames:v", "1",
             "-update", "1", "-vf", "scale=320:320:force_original_aspect_ratio=decrease",
             str(target)],
            capture_output=True,
            timeout=180,
        )
        if run.returncode == 0 and target.is_file():
            return "immagine creata"
    lines = run.stderr.decode(errors="replace").strip().splitlines()
    return "NESSUNA immagine\n" + "\n".join(lines[-8:])


def main():
    step("Versione installata", installed_version)
    step("Programma in esecuzione", lambda: json.loads(ask("/api/ping"))["version"])
    step("Creazione miniature", lambda: ask("/api/precache/status").decode().strip())
    step("Lettura NAS", lambda: json.loads(ask("/api/index/status"))["running"])
    step("Spazio libero sul PC", lambda: f"{shutil.disk_usage(DATA).free / 1e9:.1f} GB")
    step("Elenco cartella principale del NAS", lambda: f"{len(os.listdir(NAS_ROOT))} elementi")

    photo = find_in_index("IMG-20260610-WA0023.jpg", ".jpg")
    if photo:
        print("Foto di prova:", photo)
        step("Lettura della foto dal NAS", lambda: f"{len((NAS_ROOT / photo).read_bytes()) // 1024} KB")
        step(
            "Anteprima chiesta al programma",
            lambda: f"ricevuta, {len(ask('/api/thumb?path=' + urllib.parse.quote(photo), 90))} byte",
        )

    ffmpeg = find_ffmpeg()
    print("ffmpeg:", ffmpeg[0] if ffmpeg else "NON TROVATO")
    video = find_in_index("VID-20260613-WA0008.mp4", ".mp4")
    if ffmpeg and video:
        print("Video di prova:", video)
        step("Anteprima del video con ffmpeg", lambda: test_video(ffmpeg[0], NAS_ROOT / video))

    print("- Ultime miniature create:")
    try:
        lines = (DATA / "perf.log").read_text(encoding="utf-8", errors="replace").splitlines()
        print("\n".join(lines[-4:]))
    except OSError:
        print("  nessuna")
    print("FINE CONTROLLO")


if __name__ == "__main__":
    main()
