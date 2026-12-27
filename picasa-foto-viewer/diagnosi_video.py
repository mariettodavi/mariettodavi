"""Controlla perche' non compaiono le anteprime dei video.

Legge soltanto: non modifica foto, indice o cache. Scrive un'immagine di
prova nella cartella temporanea.
"""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

NAS_ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else r"\\FS6706T-EC49\Picasa - Foto")
PROGRAM = Path.home() / "PicasaFotoViewer"
DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PicasaFotoViewer"


def installed_version():
    try:
        for line in (PROGRAM / "app.py").read_text(encoding="utf-8").splitlines():
            if line.startswith("APP_VERSION"):
                return line.split('"')[1]
    except OSError as exc:
        return f"non leggibile ({exc})"
    return "?"


def running_version():
    try:
        with urllib.request.urlopen("http://127.0.0.1:8765/api/ping", timeout=5) as resp:
            return json.load(resp)["version"]
    except Exception as exc:
        return f"non risponde ({exc})"


def find_ffmpeg():
    found = [shutil.which("ffmpeg")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        winget = Path(local) / "Microsoft" / "WinGet"
        found.append(str(winget / "Links" / "ffmpeg.exe"))
        found += [str(p) for p in winget.glob("Packages/Gyan.FFmpeg*/**/ffmpeg.exe")]
    return [f for f in found if f and Path(f).exists()]


def pick_video():
    conn = sqlite3.connect(DATA / "index.db")
    row = None
    for where in ("path LIKE '%Novegro%' AND lower(path) LIKE '%.mp4'", "lower(path) LIKE '%.mp4'"):
        row = row or conn.execute(f"SELECT path FROM photos WHERE {where} LIMIT 1").fetchone()
    conn.close()
    return row[0] if row else None


def main():
    print("Versione installata:", installed_version())
    print("Versione in esecuzione:", running_version())

    candidates = find_ffmpeg()
    if not candidates:
        print("ffmpeg: NON TROVATO")
        return
    ffmpeg = candidates[0]
    print("ffmpeg:", ffmpeg)
    try:
        out = subprocess.run([ffmpeg, "-version"], capture_output=True, timeout=60)
        print("ffmpeg parte:", out.returncode, out.stdout.decode(errors="replace").split("\n")[0])
    except (OSError, subprocess.SubprocessError) as exc:
        print("ffmpeg NON PARTE:", exc)
        return

    rel = pick_video()
    if not rel:
        print("Nessun video .mp4 nell'indice.")
        return
    source = NAS_ROOT / rel
    print("Video di prova:", source)
    if not source.is_file():
        print("Il video NON si trova sul NAS.")
        return
    print(f"Dimensione: {source.stat().st_size / 1048576:.0f} MB")
    cached = DATA / "thumb_cache" / (rel + ".thumb.jpg")
    print("Anteprima gia' salvata:", "si" if cached.is_file() else "no")

    target = Path(tempfile.gettempdir()) / "diagnosi.jpg"
    # Come fa il programma: prima dal secondo 1, poi dall'inizio (video brevi).
    for seek in (["-ss", "1"], []):
        target.unlink(missing_ok=True)
        start = time.time()
        try:
            run = subprocess.run(
                [ffmpeg, "-nostdin", "-y", *seek, "-i", str(source), "-frames:v", "1",
                 "-update", "1", "-vf", "scale=320:320:force_original_aspect_ratio=decrease",
                 str(target)],
                capture_output=True,
                timeout=180,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            print("Prova fallita:", exc)
            return
        ok = run.returncode == 0 and target.is_file()
        print(f"Prova {'dal secondo 1' if seek else 'dall inizio'}: esito {run.returncode},",
              f"{time.time() - start:.1f} secondi,", "immagine creata" if ok else "NESSUNA immagine")
        if ok:
            return
    lines = run.stderr.decode(errors="replace").strip().splitlines()
    print("\n".join(lines[-12:]))


if __name__ == "__main__":
    main()
