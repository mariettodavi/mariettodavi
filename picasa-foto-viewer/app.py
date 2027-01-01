"""Visualizzatore locale delle foto del NAS (Picasa - Foto).

Mantiene un piccolo indice locale (SQLite) della struttura di cartelle e
foto del NAS, cosi' la navigazione e' istantanea invece di dover
interrogare il NAS via rete ad ogni click. L'indice viene creato al primo
avvio e poi aggiornato solo su richiesta (pulsante "Aggiorna" nell'app) o
automaticamente quando una cartella viene rinominata/spostata da qui.

Le miniature vengono generate la prima volta che servono e tenute in
cache su disco locale (thumb_cache/), mai sul NAS.
"""

import concurrent.futures
import functools
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import webbrowser
import zipfile
from datetime import datetime
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file, render_template
from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError

try:
    import pystray

    TRAY_AVAILABLE = True
except Exception:
    # Non solo ImportError: su alcuni sistemi l'inizializzazione del
    # backend dell'icona puo' fallire per altri motivi. In quel caso si
    # torna al comportamento precedente (niente icona nella barra) invece
    # di far crashare l'app all'avvio.
    TRAY_AVAILABLE = False

# Cartella del NAS da sfogliare. Modifica qui se cambia il nome del NAS
# o della cartella condivisa.
NAS_ROOT = Path(r"\\FS6706T-EC49\Picasa - Foto")

APP_ID = "picasa-foto-viewer"
# Aumenta questo numero ad ogni modifica: si vede in cima alla barra
# laterale dell'app, cosi' e' facile controllare se una build .exe e'
# davvero quella aggiornata invece di doverlo indovinare.
APP_VERSION = "3.12"
HOST = "127.0.0.1"
PORT = 8765

THUMB_SIZE = (320, 320)
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tiff"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".wmv", ".3gp"}
MEDIA_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS
INVALID_FOLDER_CHARS = r'\/:*?"<>|'

# Senza questo, ogni chiamata a subprocess.run() per ffmpeg apriva una sua
# finestra di console visibile su Windows (l'app compilata non ne ha una
# propria, quindi Windows gliene crea una nuova per il processo figlio) -
# con tante miniature video da generare in parallelo, si vedeva una
# valanga di finestre nere aprirsi una via l'altra.
SUBPROCESS_FLAGS = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def find_ffmpeg():
    """Percorso di ffmpeg (serve solo per le anteprime dei video), o None.

    Oltre al PATH si guarda dove lo mette winget: subito dopo
    l'installazione il PATH puo' non essere ancora aggiornato.
    """
    candidates = [shutil.which("ffmpeg")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        winget = Path(local) / "Microsoft" / "WinGet"
        candidates.append(str(winget / "Links" / "ffmpeg.exe"))
        candidates += [str(p) for p in winget.glob("Packages/Gyan.FFmpeg*/**/ffmpeg.exe")]
    for candidate in candidates:
        if not candidate:
            continue
        try:
            # La prima volta l'antivirus puo' trattenerlo a lungo.
            subprocess.run(
                [candidate, "-version"], capture_output=True, timeout=30, **SUBPROCESS_FLAGS
            ).check_returncode()
            return candidate
        except (OSError, subprocess.SubprocessError):
            continue
    return None


FFMPEG = find_ffmpeg()
FFMPEG_AVAILABLE = FFMPEG is not None


def app_dir():
    """Cartella dove tenere i dati persistenti (cache, indice, config).

    NON e' la cartella del programma: quella cambia ad ogni aggiornamento
    (si scarica una cartella nuova, si ricompila l'exe in una nuova
    "dist"), quindi tenerci dentro i dati persistenti li fa perdere ad
    ogni aggiornamento. Si usa invece una cartella fissa nel profilo
    utente di Windows, che resta la stessa a prescindere da dove si trova
    il programma in quel momento.
    """
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home())
    else:
        base = str(Path.home())
    data_dir = Path(base) / "PicasaFotoViewer"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def legacy_app_dir():
    """Dove venivano tenuti i dati persistenti prima di questa versione
    (accanto al programma): serve solo per spostarli una volta sola."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def migrate_legacy_data():
    """Se ci sono ancora dati nella vecchia posizione (accanto al
    programma, da prima di questa versione), li sposta nella nuova
    cartella fissa, una volta sola: cosi' l'aggiornamento a questa
    versione non fa perdere l'indice, la cache o la configurazione."""
    old_dir = legacy_app_dir()
    new_dir = app_dir()
    if old_dir.resolve() == new_dir.resolve():
        return
    for name in ("config.json", "index.db", "thumb_cache", "perf.log"):
        old_path = old_dir / name
        new_path = new_dir / name
        if old_path.exists() and not new_path.exists():
            try:
                shutil.move(str(old_path), str(new_path))
            except OSError:
                pass


migrate_legacy_data()

CACHE_ROOT = app_dir() / "thumb_cache"
DB_PATH = app_dir() / "index.db"
# Configurazione locale (indirizzo e API key di Immich): NON viene mai
# pubblicata su GitHub, resta solo sul tuo PC in una cartella fissa che
# non cambia mai ad ogni aggiornamento. Vedi config.example.json per il
# formato.
CONFIG_PATH = app_dir() / "config.json"
# Quanto tempo impiega a leggere/ridurre ogni foto NUOVA (non quelle gia'
# in cache): utile per capire se la lentezza e' la rete verso il NAS o
# altro. Si puo' cancellare in ogni momento, si ricrea da sola.
PERF_LOG = app_dir() / "perf.log"

app = Flask(__name__)


def load_config():
    """Legge config.json. Ritorna (config, errore).

    errore e' None se il file non esiste (Immich semplicemente non e'
    configurato, va bene cosi') oppure se e' tutto ok; e' valorizzato solo
    se il file ESISTE ma non si riesce a leggerlo, cosi' l'errore arriva
    fino all'interfaccia invece di essere ignorato in silenzio.
    """
    defaults = {"immich_url": "", "immich_api_key": ""}
    if not CONFIG_PATH.exists():
        return defaults, None
    try:
        # utf-8-sig invece di utf-8: tollera il carattere invisibile (BOM)
        # che Blocco Note su Windows a volte mette all'inizio del file
        # quando lo salvi come "UTF-8", che altrimenti rompe il JSON.
        with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        return defaults, f"config.json presente ma non leggibile: {exc}"
    defaults.update({k: data.get(k, v) for k, v in defaults.items()})
    return defaults, None


# ---------------------------------------------------------------------------
# Indice locale (SQLite)
# ---------------------------------------------------------------------------

def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    # WAL: mentre l'indice viene riscritto, sfogliare continua a funzionare.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS folders ("
        "path TEXT PRIMARY KEY, parent TEXT NOT NULL, name TEXT NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_folders_parent ON folders(parent)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS photos ("
        "path TEXT PRIMARY KEY, folder TEXT NOT NULL, name TEXT NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_photos_folder ON photos(folder)")
    # Cartelle nascoste: scelta solo locale, non tocca il NAS e non viene
    # mai cancellata da un reindex.
    conn.execute("CREATE TABLE IF NOT EXISTS hidden_folders (path TEXT PRIMARY KEY)")
    # Nomi degli album gia' presenti su Immich (minuscolo, per confronto
    # case-insensitive), aggiornati insieme al resto quando premi "Aggiorna".
    conn.execute("CREATE TABLE IF NOT EXISTS immich_albums (name_lower TEXT PRIMARY KEY)")
    return conn


# Stato dell'ultimo tentativo di collegamento a Immich, mostrato nell'app
# cosi' non serve indovinare a distanza perche' i badge non compaiono.
# "checked" parte False e diventa True solo alla FINE del primo controllo:
# serve a distinguere "non ho ancora controllato" da "ho controllato ed e'
# andata male", altrimenti nei primi secondi dopo l'avvio (mentre il
# controllo gira ancora in background) l'interfaccia mostrava un falso
# "errore sconosciuto" solo perche' non c'era ancora stata risposta.
IMMICH_STATUS = {"configured": False, "ok": False, "error": None, "albumCount": 0, "checked": False}


def fetch_immich_album_names():
    """Scarica i nomi degli album da Immich.

    Ritorna (nomi, None) se va bene, oppure (None, messaggio_errore) —
    il messaggio serve a capire subito cosa non va, senza dover
    indovinare (config mancante, url sbagliato, chiave sbagliata, ecc.).
    """
    config, config_error = load_config()
    if config_error:
        return None, config_error
    url = config["immich_url"].strip().rstrip("/")
    api_key = config["immich_api_key"].strip()
    if not url or not api_key:
        return None, "config.json incompleto (serve sia immich_url che immich_api_key)"
    try:
        req = urllib.request.Request(
            f"{url}/api/albums", headers={"x-api-key": api_key, "Accept": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=3) as resp:
            albums = json.loads(resp.read().decode("utf-8"))
        if not isinstance(albums, list):
            return None, "risposta di Immich in un formato inatteso"
        names = set()
        for album in albums:
            name = album.get("albumName") or album.get("name")
            if name:
                names.add(name.strip().lower())
        return names, None
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return None, "Immich ha rifiutato la API key (401, controlla config.json)"
        return None, f"Immich ha risposto con errore {exc.code}"
    except urllib.error.URLError as exc:
        return None, f"impossibile raggiungere {url}: {exc.reason}"
    except TimeoutError:
        return None, f"{url} non ha risposto in tempo (controlla indirizzo/porta)"
    except Exception as exc:
        return None, f"errore imprevisto: {exc}"


def refresh_immich_albums():
    """Aggiorna la tabella locale degli album Immich (bloccante: va chiamata
    sempre in un thread separato, vedi refresh_immich_albums_async)."""
    # "configured" significa "esiste un config.json da leggere": lo
    # mostriamo comunque anche se e' incompleto o rotto, cosi' l'errore
    # arriva a chi lo sta guardando invece di sparire nel nulla.
    IMMICH_STATUS["configured"] = CONFIG_PATH.exists()

    names, error = fetch_immich_album_names()
    if names is None:
        IMMICH_STATUS["ok"] = False
        IMMICH_STATUS["error"] = error
        IMMICH_STATUS["checked"] = True
        return False

    conn = get_db()
    with conn:
        conn.execute("DELETE FROM immich_albums")
        conn.executemany(
            "INSERT INTO immich_albums(name_lower) VALUES (?)", [(n,) for n in names]
        )
    conn.close()
    IMMICH_STATUS["ok"] = True
    IMMICH_STATUS["error"] = None
    IMMICH_STATUS["albumCount"] = len(names)
    IMMICH_STATUS["checked"] = True
    return True


def refresh_immich_albums_async():
    """Come refresh_immich_albums, ma in background: una Immich lenta o
    irraggiungibile non deve mai rallentare l'avvio dell'app o il pulsante
    Aggiorna (era proprio questo il bug che rallentava tutto)."""
    threading.Thread(target=refresh_immich_albums, daemon=True).start()


# Stato dell'ultima lettura del NAS, mostrato nell'interfaccia.
INDEX_STATUS = {"running": False}
INDEX_LOCK = threading.Lock()  # una sola scansione alla volta
DB_WRITE_LOCK = threading.Lock()
# Aumenta ad ogni rinomina/spostamento/eliminazione fatti dall'app: se
# succede mentre il NAS viene letto, la lettura e' superata e va rifatta.
TREE_CHANGES = 0


TRASH_NAME = "_Cestino"  # foto eliminate, sul NAS: il programma non la mostra


def scan_nas():
    """Legge l'albero del NAS in memoria, senza toccare l'indice.

    Ritorna (cartelle, foto, date_di_modifica), oppure None se il NAS non e'
    raggiungibile. scandir su Windows fornisce le date insieme all'elenco,
    quindi non serve interrogare il NAS file per file.
    """
    folders, photos, mtimes = [], [], {}
    pending = [""]
    while pending:
        rel = pending.pop()
        try:
            with os.scandir(NAS_ROOT / rel if rel else NAS_ROOT) as it:
                entries = list(it)
        except OSError:
            if not rel:
                return None
            continue
        for entry in entries:
            child = f"{rel}/{entry.name}" if rel else entry.name
            if child == TRASH_NAME:
                continue
            try:
                if entry.is_dir():
                    folders.append((child, rel, entry.name))
                    if not entry.is_symlink():
                        pending.append(child)
                elif Path(entry.name).suffix.lower() in MEDIA_EXTENSIONS:
                    mtimes[child] = entry.stat().st_mtime
                    photos.append((child, rel, entry.name))
            except OSError:
                continue
    # Se il NAS e' caduto a meta', non sostituire l'indice con uno monco.
    if not NAS_ROOT.is_dir():
        return None
    return folders, photos, mtimes


def rebuild_index():
    """Rilegge il NAS e aggiorna l'indice locale.

    Ritorna {percorso: data di modifica} delle foto, oppure None.
    """
    with INDEX_LOCK:
        INDEX_STATUS["running"] = True
        try:
            while True:
                changes_before = TREE_CHANGES
                result = scan_nas()
                if result is None:
                    return None
                folders, photos, mtimes = result
                with DB_WRITE_LOCK:
                    if changes_before != TREE_CHANGES:
                        continue
                    conn = get_db()
                    with conn:
                        conn.execute("DELETE FROM folders")
                        conn.execute("DELETE FROM photos")
                        conn.executemany(
                            "INSERT INTO folders(path, parent, name) VALUES (?, ?, ?)", folders
                        )
                        conn.executemany(
                            "INSERT INTO photos(path, folder, name) VALUES (?, ?, ?)", photos
                        )
                    conn.close()
                return mtimes
        finally:
            INDEX_STATUS["running"] = False


def refresh_then_precache():
    mtimes = rebuild_index()
    if mtimes is not None:
        precache_thumbnails_worker(mtimes)


@functools.lru_cache(maxsize=20000)
def album_key(name):
    """Nome da confrontare: le date con / . - _ sono uguali (una cartella
    non puo' contenere "/"), e un punto in piu' o un doppio spazio non contano."""
    key = re.sub(r"(?<=\d)[/.\-_](?=\d)", "-", name.lower())
    key = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", key)
    return " ".join(key.split())


def folder_matches_immich_album(folder_name, immich_names_lower):
    """True se il nome della cartella corrisponde a un album Immich.

    Non deve essere per forza identico: molte cartelle hanno in fondo un
    suffisso in piu' (es. "Alessandra Teatro 2005" su Immich contro
    "Alessandra Teatro 2005 X" sul NAS), quindi basta che la cartella
    inizi con il nome dell'album.
    """
    folder = album_key(folder_name)
    for album in map(album_key, immich_names_lower):
        if album and (folder == album or folder.startswith(album + " ")):
            return True
    return False


def db_list_subfolders(rel, show_hidden=False):
    conn = get_db()
    rows = conn.execute(
        "SELECT path, name, "
        "EXISTS(SELECT 1 FROM folders c WHERE c.parent = folders.path) AS has_children, "
        "EXISTS(SELECT 1 FROM hidden_folders h WHERE h.path = folders.path) AS is_hidden, "
        "(SELECT COUNT(*) FROM photos p WHERE p.folder = folders.path) AS photo_count "
        "FROM folders WHERE parent = ? ORDER BY name COLLATE NOCASE",
        (rel,),
    ).fetchall()
    immich_names = [r["name_lower"] for r in conn.execute("SELECT name_lower FROM immich_albums")]
    conn.close()
    result = []
    for row in rows:
        if row["is_hidden"] and not show_hidden:
            continue
        result.append({
            "name": row["name"],
            "path": row["path"],
            "hasChildren": bool(row["has_children"]),
            "hidden": bool(row["is_hidden"]),
            "inImmich": folder_matches_immich_album(row["name"], immich_names),
            "photoCount": row["photo_count"],
        })
    return result


MONTHS = ("gennaio febbraio marzo aprile maggio giugno luglio agosto "
          "settembre ottobre novembre dicembre").split()


def search_text(text):
    """Minuscolo e senza accenti, per confrontare cio' che si scrive."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


def db_search_folders(query, show_hidden=False, limit=100):
    """Cartelle il cui percorso contiene tutte le parole cercate, almeno una
    nel nome stesso (altrimenti "nipoti" elencherebbe tutto cio' che c'e'
    dentro Nipoti). Legge solo l'indice locale."""
    words = search_text(query).split()
    if not words:
        return []
    conn = get_db()
    rows = conn.execute(
        "SELECT path, parent, name, "
        "(SELECT COUNT(*) FROM photos p WHERE p.folder = folders.path) AS photo_count "
        "FROM folders"
    ).fetchall()
    hidden = [r["path"] for r in conn.execute("SELECT path FROM hidden_folders")]
    immich_names = [r["name_lower"] for r in conn.execute("SELECT name_lower FROM immich_albums")]
    conn.close()
    found = []
    for row in rows:
        path = row["path"]
        if not show_hidden and any(path == h or path.startswith(h + "/") for h in hidden):
            continue
        # La data si vede come "8 dicembre 2026": si deve poter cercare cosi'.
        date = re.search(r"\d{1,2}[-._ ](\d{1,2})[-._ ](?:19|20)\d\d", row["name"])
        month = MONTHS[int(date[1]) - 1] if date and 1 <= int(date[1]) <= 12 else ""
        name = search_text(f"{row['name']} {month}")
        everything = f"{search_text(row['parent'])} {name}"
        if all(w in everything for w in words) and any(w in name for w in words):
            found.append({
                "name": row["name"],
                "path": path,
                "parent": row["parent"],
                "photoCount": row["photo_count"],
                "inImmich": folder_matches_immich_album(row["name"], immich_names),
            })
    found.sort(key=lambda f: (f["name"].casefold(), f["path"].casefold()))
    return found[:limit]


def add_covers(folders, show_hidden):
    """Aggiunge a ogni cartella la foto di copertina e il totale delle foto
    (comprese le sottocartelle). Legge solo l'indice locale."""
    visible = "" if show_hidden else (
        " AND NOT EXISTS(SELECT 1 FROM hidden_folders h WHERE photos.folder = h.path "
        "OR (photos.folder >= h.path || '/' AND photos.folder < h.path || '0'))"
    )
    conn = get_db()
    for folder in folders:
        path = folder["path"]
        # "0" e' il carattere subito dopo "/": l'intervallo prende tutte e
        # sole le sottocartelle, usando l'indice.
        where = "(folder = ? OR (folder >= ? AND folder < ?))" + visible
        args = (path, path + "/", path + "0")
        folder["totalCount"] = conn.execute(
            f"SELECT COUNT(*) FROM photos WHERE {where}", args
        ).fetchone()[0]
        rows = conn.execute(
            f"SELECT path, name FROM photos WHERE {where} "
            "ORDER BY folder, name COLLATE NOCASE LIMIT 20",
            args,
        ).fetchall()
        images = [r for r in rows if Path(r["name"]).suffix.lower() in IMAGE_EXTENSIONS]
        chosen = images or rows
        folder["cover"] = chosen[0]["path"] if chosen else None
    conn.close()
    return folders


def db_list_photos(rel):
    conn = get_db()
    rows = conn.execute(
        "SELECT path, name FROM photos WHERE folder = ? ORDER BY name COLLATE NOCASE",
        (rel,),
    ).fetchall()
    conn.close()
    return [
        {
            "name": row["name"],
            "path": row["path"],
            "isVideo": Path(row["name"]).suffix.lower() in VIDEO_EXTENSIONS,
        }
        for row in rows
    ]


def db_rename_subtree(old_rel, new_rel):
    """Aggiorna l'indice dopo che una cartella e' stata rinominata/spostata,
    senza dover rileggere tutto il NAS da capo."""
    conn = get_db()
    with conn:
        folders = conn.execute(
            "SELECT path FROM folders WHERE path = ? OR path LIKE ?",
            (old_rel, old_rel + "/%"),
        ).fetchall()
        for row in folders:
            new_path = new_rel + row["path"][len(old_rel):]
            new_parent = os.path.dirname(new_path).replace("\\", "/")
            new_name = os.path.basename(new_path)
            conn.execute(
                "UPDATE folders SET path=?, parent=?, name=? WHERE path=?",
                (new_path, new_parent, new_name, row["path"]),
            )

        photos = conn.execute(
            "SELECT path, folder, name FROM photos WHERE folder = ? OR folder LIKE ?",
            (old_rel, old_rel + "/%"),
        ).fetchall()
        for row in photos:
            new_folder = new_rel + row["folder"][len(old_rel):]
            new_path = f"{new_folder}/{row['name']}" if new_folder else row["name"]
            conn.execute(
                "UPDATE photos SET path=?, folder=? WHERE path=?",
                (new_path, new_folder, row["path"]),
            )

        hidden = conn.execute(
            "SELECT path FROM hidden_folders WHERE path = ? OR path LIKE ?",
            (old_rel, old_rel + "/%"),
        ).fetchall()
        for row in hidden:
            new_path = new_rel + row["path"][len(old_rel):]
            conn.execute(
                "UPDATE hidden_folders SET path=? WHERE path=?", (new_path, row["path"])
            )
    conn.close()


def db_delete_photo(rel):
    conn = get_db()
    with conn:
        conn.execute("DELETE FROM photos WHERE path = ?", (rel,))
    conn.close()


def db_delete_subtree(rel):
    """Rimuove dall'indice locale una cartella e tutto cio' che contiene."""
    conn = get_db()
    with conn:
        conn.execute("DELETE FROM folders WHERE path = ? OR path LIKE ?", (rel, rel + "/%"))
        conn.execute("DELETE FROM photos WHERE folder = ? OR folder LIKE ?", (rel, rel + "/%"))
        conn.execute(
            "DELETE FROM hidden_folders WHERE path = ? OR path LIKE ?", (rel, rel + "/%")
        )
    conn.close()


# ---------------------------------------------------------------------------
# Accesso al filesystem del NAS
# ---------------------------------------------------------------------------

def normalize_rel(rel):
    """Valida un percorso relativo solo a livello di testo (nessun accesso
    al NAS): usato dagli endpoint che leggono dall'indice locale, cosi'
    sfogliare le cartelle non deve mai aspettare il NAS."""
    rel = (rel or "").strip().replace("\\", "/").strip("/")
    parts = [p for p in rel.split("/") if p]
    if any(p in ("..", ".") for p in parts):
        abort(400, "Percorso non valido")
    return "/".join(parts)


def safe_rel_path(rel):
    """Risolve un percorso relativo dentro NAS_ROOT, impedendo di uscirne.

    Usato solo dagli endpoint che devono davvero toccare il NAS (foto,
    miniature, rinomina, sposta).
    """
    rel = (rel or "").strip().replace("\\", "/")
    nas_resolved = NAS_ROOT.resolve()
    candidate = (nas_resolved / rel).resolve() if rel else nas_resolved
    if candidate != nas_resolved and nas_resolved not in candidate.parents:
        abort(400, "Percorso non valido")
    return candidate


def thumbnail_path_for(abs_source):
    rel = abs_source.resolve().relative_to(NAS_ROOT.resolve())
    return CACHE_ROOT / rel.parent / (rel.name + ".thumb.jpg")


def log_perf(line):
    try:
        with open(PERF_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def generate_image_thumbnail(abs_source, thumb_path):
    try:
        with Image.open(abs_source) as img:
            # draft: per i JPEG, fa decodificare al volo una versione gia'
            # ridotta invece di decodificare tutta la foto a piena
            # risoluzione solo per poi rimpicciolirla. Su foto di
            # smartphone (spesso 12+ megapixel) e' molte volte piu' veloce
            # ed e' pensato apposta per generare miniature.
            img.draft("RGB", THUMB_SIZE)
            # Le foto da telefono scattate in verticale vanno ruotate.
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail(THUMB_SIZE)
            img.save(thumb_path, "JPEG", quality=85)
    except (UnidentifiedImageError, OSError):
        return False
    return True


def generate_video_thumbnail(abs_source, thumb_path):
    """Estrae un fotogramma dal video con ffmpeg e lo salva come
    miniatura. Prova al secondo 1 (evita spesso un primo fotogramma nero
    o sfocato); se il video e' piu' corto, riprova dal primissimo
    fotogramma invece di rinunciare subito."""
    if not FFMPEG_AVAILABLE:
        return False
    scale = f"scale={THUMB_SIZE[0]}:{THUMB_SIZE[1]}:force_original_aspect_ratio=decrease"
    for seek_args in (["-ss", "1"], []):
        try:
            result = subprocess.run(
                [
                    FFMPEG, "-y", *seek_args, "-i", str(abs_source),
                    "-frames:v", "1", "-update", "1", "-vf", scale,
                    str(thumb_path),
                ],
                capture_output=True,
                timeout=30,
                **SUBPROCESS_FLAGS,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        if result.returncode == 0 and thumb_path.exists():
            return True
    return False


def ensure_thumbnail(abs_source):
    thumb_path = thumbnail_path_for(abs_source)
    try:
        source_mtime = abs_source.stat().st_mtime
    except OSError:
        return None
    if thumbnail_is_current(thumb_path, source_mtime):
        return thumb_path
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    # Nome corto apposta: su Windows i percorsi lunghi hanno un limite.
    tmp_path = thumb_path.parent / f"~{threading.get_ident()}.tmp.jpg"
    start = time.time()
    if abs_source.suffix.lower() in VIDEO_EXTENSIONS:
        ok = generate_video_thumbnail(abs_source, tmp_path)
    else:
        ok = generate_image_thumbnail(abs_source, tmp_path)
    try:
        if ok:
            os.replace(tmp_path, thumb_path)
        else:
            tmp_path.unlink(missing_ok=True)
    except OSError:
        ok = False
        tmp_path.unlink(missing_ok=True)
    if not ok:
        return None
    elapsed = time.time() - start
    try:
        size_kb = abs_source.stat().st_size / 1024
    except OSError:
        size_kb = -1
    timestamp = datetime.now().strftime("%H:%M:%S")
    log_perf(f"{timestamp}  {elapsed:6.2f}s  {size_kb:8.0f} KB  {abs_source.name}")
    return thumb_path


def thumbnail_is_current(thumb_path, source_mtime):
    try:
        info = thumb_path.stat()
    except OSError:
        return False
    return info.st_size > 0 and info.st_mtime >= source_mtime


# Stato della pre-generazione delle miniature in background, mostrato
# nell'app cosi' si vede il progresso invece di scoprirlo per caso.
PRECACHE_STATUS = {"running": False, "total": 0, "done": 0}
PRECACHE_LOCK = threading.Lock()
# Con 12 letture insieme il NAS si saturava: 22 secondi per un elenco di 25
# cartelle. Poche letture alla volta lasciano spazio a chi sta sfogliando.
PRECACHE_WORKERS = 3
THUMB_WORKERS = 3  # miniature richieste dallo schermo
# Mentre si sfoglia, la creazione in sottofondo si ferma: 12 letture dal NAS
# insieme rallentavano proprio le cartelle che si stavano aprendo.
PRECACHE_PAUSE = 5  # secondi senza usare il programma prima di riprendere
LAST_BROWSE = 0.0


@app.before_request
def note_browsing():
    global LAST_BROWSE
    if request.path in ("/api/tree", "/api/photos", "/api/thumb", "/api/full"):
        LAST_BROWSE = time.time()


# Miniature chieste dal browser e non ancora pronte. La richiesta risponde
# subito "non ancora" e il browser ripassa: nessuna richiesta resta in attesa,
# quindi quelle gia' pronte compaiono sempre subito.
WANTED = {}  # percorso -> ultima volta che il browser l'ha chiesta
MAKING = set()
FAILED = {}  # percorso -> quando e' fallita
WANTED_LOCK = threading.Condition()
WANTED_TTL = 6  # non richiesta da tot secondi: si e' cambiata cartella
FAILED_TTL = 120  # poi si riprova
_thumb_workers = []


def request_thumbnail(rel):
    """Mette in coda la miniatura. False se e' fallita da poco."""
    with WANTED_LOCK:
        if time.time() - FAILED.get(rel, 0) < FAILED_TTL:
            return False
        WANTED[rel] = time.time()
        if not _thumb_workers:
            for _ in range(THUMB_WORKERS):
                worker = threading.Thread(target=thumbnail_worker, daemon=True)
                worker.start()
                _thumb_workers.append(worker)
        WANTED_LOCK.notify_all()
    return True


def next_wanted():
    with WANTED_LOCK:
        while True:
            now = time.time()
            for rel, asked in list(WANTED.items()):
                if now - asked > WANTED_TTL:
                    del WANTED[rel]
                elif rel not in MAKING:
                    MAKING.add(rel)
                    return rel
            WANTED_LOCK.wait(1)


def thumbnail_worker():
    while True:
        rel = next_wanted()
        ok = False
        try:
            abs_source = safe_rel_path(rel)
            ok = abs_source.is_file() and ensure_thumbnail(abs_source) is not None
        except Exception as exc:  # il lavoratore non deve mai fermarsi
            print(f"Miniatura non riuscita per {rel}: {exc}", file=sys.stderr)
        with WANTED_LOCK:
            MAKING.discard(rel)
            WANTED.pop(rel, None)
            if ok or (CACHE_ROOT / (rel + ".thumb.jpg")).is_file():
                FAILED.pop(rel, None)
            else:
                FAILED[rel] = time.time()


def wait_until_idle():
    while WANTED or time.time() - LAST_BROWSE < PRECACHE_PAUSE:
        PRECACHE_STATUS["paused"] = True
        time.sleep(0.5)
    PRECACHE_STATUS["paused"] = False


def precache_thumbnails_worker(mtimes):
    """Crea solo le miniature che mancano. Il confronto e' fra la data letta
    durante la scansione e la cache locale: per le foto gia' pronte il NAS
    non viene toccato."""
    with PRECACHE_LOCK:
        if PRECACHE_STATUS["running"]:
            return  # gia' in corso, non farne partire un altro insieme
        PRECACHE_STATUS.update(running=True, total=0, done=0)

    def process(rel):
        try:
            wait_until_idle()
            ensure_thumbnail((NAS_ROOT / rel).resolve())
        finally:
            with PRECACHE_LOCK:
                PRECACHE_STATUS["done"] += 1

    try:
        missing = [
            rel
            for rel, mtime in mtimes.items()
            if (FFMPEG_AVAILABLE or Path(rel).suffix.lower() not in VIDEO_EXTENSIONS)
            and not thumbnail_is_current(CACHE_ROOT / (rel + ".thumb.jpg"), mtime)
        ]
        missing.sort(key=lambda rel: Path(rel).suffix.lower() in VIDEO_EXTENSIONS)
        PRECACHE_STATUS["total"] = len(missing)
        with concurrent.futures.ThreadPoolExecutor(max_workers=PRECACHE_WORKERS) as ex:
            list(ex.map(process, missing))
    finally:
        with PRECACHE_LOCK:
            PRECACHE_STATUS["running"] = False


def record_tree_change(db_update, *args):
    global TREE_CHANGES
    TREE_CHANGES += 1
    with DB_WRITE_LOCK:
        db_update(*args)


def error_response(message, status):
    return jsonify({"error": message}), status


def move_cache_dir(old_rel, new_rel):
    """Sposta la cache miniature insieme alla cartella, se esiste (best-effort)."""
    old_cache = CACHE_ROOT / old_rel
    if not old_cache.is_dir():
        return
    new_cache = CACHE_ROOT / new_rel
    try:
        new_cache.parent.mkdir(parents=True, exist_ok=True)
        old_cache.rename(new_cache)
    except OSError:
        pass


@app.after_request
def add_cache_headers(response):
    # La pagina e gli script/CSS non devono mai restare in cache nel
    # browser (altrimenti dopo un aggiornamento dell'app si rischia di
    # vedere ancora la versione vecchia). Le miniature e le foto invece
    # possono restare in cache tranquillamente: il browser le ritiene
    # valide finche' non cambia il percorso o la data di modifica del
    # file, quindi navigare avanti e indietro tra le stesse cartelle non
    # le ridownloada ogni volta dal server locale.
    # Gli errori non si tengono mai: un'anteprima fallita (es. ffmpeg non
    # ancora installato) restava vuota nel browser per un giorno intero.
    if request.path.startswith(("/api/thumb", "/api/full")) and response.status_code in (200, 206, 304):
        response.headers["Cache-Control"] = "private, max-age=86400"
    else:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/")
def index():
    return render_template(
        "index.html",
        root_label=NAS_ROOT.name or str(NAS_ROOT).rstrip("\\/").split("\\")[-1],
        app_version=APP_VERSION,
        ffmpeg_available=FFMPEG_AVAILABLE,
    )


@app.route("/api/ping")
def api_ping():
    return jsonify({"app": APP_ID, "version": APP_VERSION})


@app.route("/api/tree")
def api_tree():
    rel = normalize_rel(request.args.get("path", ""))
    show_hidden = request.args.get("showHidden") == "1"
    folders = db_list_subfolders(rel, show_hidden)
    if request.args.get("covers") == "1":
        add_covers(folders, show_hidden)
    return jsonify(folders)


@app.route("/api/search")
def api_search():
    show_hidden = request.args.get("showHidden") == "1"
    return jsonify(db_search_folders(request.args.get("q", ""), show_hidden))


@app.route("/api/photos")
def api_photos():
    rel = normalize_rel(request.args.get("path", ""))
    return jsonify(db_list_photos(rel))


@app.route("/api/reindex", methods=["POST"])
def api_reindex():
    if not NAS_ROOT.is_dir():
        return error_response(f"Impossibile raggiungere il NAS: {NAS_ROOT}", 503)
    refresh_immich_albums_async()
    if not INDEX_STATUS["running"]:
        # Subito "running", cosi' l'interfaccia non lo crede gia' finito.
        INDEX_STATUS["running"] = True
        threading.Thread(target=refresh_then_precache, daemon=True).start()
    return jsonify({"ok": True})


@app.route("/api/immich/status")
def api_immich_status():
    return jsonify(IMMICH_STATUS)


@app.route("/api/precache/status")
def api_precache_status():
    return jsonify(PRECACHE_STATUS)


@app.route("/api/index/status")
def api_index_status():
    return jsonify(INDEX_STATUS)


@app.route("/api/immich/albums")
def api_immich_albums_debug():
    """Elenco (in minuscolo) degli album letti da Immich, solo per
    verificare che i nomi coincidano davvero con quelli delle cartelle."""
    conn = get_db()
    rows = conn.execute("SELECT name_lower FROM immich_albums ORDER BY name_lower").fetchall()
    conn.close()
    return jsonify([row["name_lower"] for row in rows])


@app.route("/api/thumb")
def api_thumb():
    rel = normalize_rel(request.args.get("path", ""))
    if ":" in rel:
        abort(400, "Percorso non valido")
    # Miniatura gia' pronta: si serve dal disco locale senza interrogare il
    # NAS. Se la foto originale cambia, ci pensa il controllo in sottofondo.
    cached = CACHE_ROOT / (rel + ".thumb.jpg")
    if rel and cached.is_file() and cached.stat().st_size > 0:
        return send_file(cached, mimetype="image/jpeg")
    if not rel:
        abort(404)
    if not request_thumbnail(rel):
        abort(415, "Impossibile generare la miniatura")
    return "", 202


@app.route("/api/full")
def api_full():
    abs_source = safe_rel_path(request.args.get("path", ""))
    if not abs_source.is_file():
        abort(404)
    return send_file(abs_source)


@app.route("/api/folder/rename", methods=["POST"])
def api_folder_rename():
    data = request.get_json(silent=True) or {}
    rel = (data.get("path") or "").strip()
    new_name = (data.get("newName") or "").strip()

    if not rel:
        return error_response("Non puoi rinominare la cartella principale", 400)
    if not new_name or any(ch in new_name for ch in INVALID_FOLDER_CHARS):
        return error_response(
            "Il nome della cartella non può essere vuoto o contenere: " + INVALID_FOLDER_CHARS,
            400,
        )

    abs_path = safe_rel_path(rel)
    if not abs_path.is_dir():
        return error_response("Cartella non trovata", 404)

    new_abs = abs_path.parent / new_name
    if new_abs.exists() and new_abs.resolve() != abs_path.resolve():
        return error_response("Esiste già una cartella con questo nome", 409)

    try:
        os.rename(abs_path, new_abs)
    except OSError as exc:
        return error_response(f"Impossibile rinominare: {exc}", 500)

    new_rel = os.path.relpath(new_abs, NAS_ROOT).replace("\\", "/")
    move_cache_dir(rel, new_rel)
    record_tree_change(db_rename_subtree, rel, new_rel)
    return jsonify({"path": new_rel, "name": new_name})


@app.route("/api/folder/move", methods=["POST"])
def api_folder_move():
    data = request.get_json(silent=True) or {}
    rel = (data.get("path") or "").strip()
    dest_rel = (data.get("destPath") or "").strip()

    if not rel:
        return error_response("Non puoi spostare la cartella principale", 400)

    abs_path = safe_rel_path(rel)
    dest_abs = safe_rel_path(dest_rel)
    if not abs_path.is_dir():
        return error_response("Cartella non trovata", 404)
    if not dest_abs.is_dir():
        return error_response("Cartella di destinazione non trovata", 404)

    abs_resolved = abs_path.resolve()
    dest_resolved = dest_abs.resolve()
    if dest_resolved == abs_resolved or abs_resolved in dest_resolved.parents:
        return error_response("Non puoi spostare una cartella dentro se stessa", 400)
    if dest_resolved == abs_resolved.parent:
        return error_response("La cartella è già in questa posizione", 400)

    new_abs = dest_abs / abs_path.name
    if new_abs.exists():
        return error_response("Esiste già una cartella con questo nome nella destinazione", 409)

    try:
        shutil.move(str(abs_path), str(new_abs))
    except OSError as exc:
        return error_response(f"Impossibile spostare: {exc}", 500)

    new_rel = os.path.relpath(new_abs, NAS_ROOT).replace("\\", "/")
    move_cache_dir(rel, new_rel)
    record_tree_change(db_rename_subtree, rel, new_rel)
    return jsonify({"path": new_rel})


@app.route("/api/folder/hide", methods=["POST"])
def api_folder_hide():
    data = request.get_json(silent=True) or {}
    rel = (data.get("path") or "").strip()
    if not rel:
        return error_response("Non puoi nascondere la cartella principale", 400)
    conn = get_db()
    with conn:
        conn.execute("INSERT OR IGNORE INTO hidden_folders(path) VALUES (?)", (rel,))
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/folder/unhide", methods=["POST"])
def api_folder_unhide():
    data = request.get_json(silent=True) or {}
    rel = (data.get("path") or "").strip()
    conn = get_db()
    with conn:
        conn.execute("DELETE FROM hidden_folders WHERE path = ?", (rel,))
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/photo/delete", methods=["POST"])
def api_photo_delete():
    """Toglie una foto dalla sua cartella spostandola nel cestino sul NAS
    (le cartelle di rete non hanno il cestino di Windows)."""
    data = request.get_json(silent=True) or {}
    rel = normalize_rel(data.get("path"))
    if not rel or ":" in rel:
        return error_response("Percorso non valido", 400)
    source = safe_rel_path(rel)
    if source.suffix.lower() not in MEDIA_EXTENSIONS or not source.is_file():
        return error_response("Foto non trovata", 404)

    target = NAS_ROOT / TRASH_NAME / rel
    number = 2
    while target.exists():  # mai sovrascrivere una foto gia' nel cestino
        target = target.with_name(f"{source.stem} ({number}){source.suffix}")
        number += 1
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        # Su Windows un file ancora in lettura non si sposta: si riprova.
        for attempt in range(10):
            try:
                os.rename(source, target)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.4)
    except OSError as exc:
        return error_response(f"Impossibile eliminare la foto: {exc}", 500)
    try:
        (CACHE_ROOT / (rel + ".thumb.jpg")).unlink(missing_ok=True)
    except OSError:
        pass
    record_tree_change(db_delete_photo, rel)
    return jsonify({"ok": True})


@app.route("/api/folder/delete", methods=["POST"])
def api_folder_delete():
    """Elimina una cartella e tutto il suo contenuto DAVVERO dal NAS.

    Richiede che il nome della cartella venga ridigitato esattamente come
    conferma, per evitare cancellazioni accidentali: non e' recuperabile.
    """
    data = request.get_json(silent=True) or {}
    rel = (data.get("path") or "").strip()
    confirm_name = (data.get("confirmName") or "").strip()

    if not rel:
        return error_response("Non puoi eliminare la cartella principale", 400)

    abs_path = safe_rel_path(rel)
    if not abs_path.is_dir():
        return error_response("Cartella non trovata", 404)

    if confirm_name != abs_path.name:
        return error_response(
            "Il nome digitato non corrisponde al nome della cartella da eliminare", 400
        )

    try:
        shutil.rmtree(abs_path)
    except OSError as exc:
        return error_response(f"Impossibile eliminare: {exc}", 500)

    record_tree_change(db_delete_subtree, rel)

    cache_dir = CACHE_ROOT / rel
    if cache_dir.is_dir():
        shutil.rmtree(cache_dir, ignore_errors=True)

    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Nuove foto: cartelle nuove e zip scaricati da Immich o Google Foto
# ---------------------------------------------------------------------------

DOWNLOADS_DIR = Path.home() / "Downloads"
# Code aggiunte al nome dello zip scaricato, da non mettere nel nome cartella:
ZIP_NAME_SUFFIXES = [
    re.compile(r" \(\d+\)$"),  # il browser, se il file c'era gia': "nome (1)"
    re.compile(r"-\d{8}_\d{6}(\+\d+)?$"),  # Immich: "-20261227_195207"
    re.compile(r"(-\d{8}T\d{6}Z)?-\d{1,2}-\d{3}$"),  # Google: "-1-001"
    re.compile(r"-\d{8}T\d{6}Z(-\d{3})?$"),  # Google: "-20261227T195207Z-001"
]


def suggested_folder_name(stem):
    for suffix in ZIP_NAME_SUFFIXES:
        stem = suffix.sub("", stem)
    return stem.strip()
IMPORT_STATUS = {"running": False, "done": 0, "total": 0, "error": None, "warning": None, "path": None}
IMPORT_LOCK = threading.Lock()


def new_folder_target(parent_rel, name):
    """Controlla nome e posizione di una cartella nuova.

    Ritorna (percorso_assoluto, percorso_relativo, errore).
    """
    # Windows toglie da solo punti e spazi in fondo ai nomi.
    name = (name or "").strip().rstrip(". ")
    if not name or any(ch in name for ch in INVALID_FOLDER_CHARS):
        return None, None, "Il nome non può essere vuoto o contenere: " + INVALID_FOLDER_CHARS
    parent_rel = normalize_rel(parent_rel)
    parent_abs = safe_rel_path(parent_rel)
    if not parent_abs.is_dir():
        return None, None, "Cartella di destinazione non trovata"
    target = parent_abs / name
    if target.exists():
        return None, None, f'"{name}" esiste già qui: scegli un altro nome'
    return target, f"{parent_rel}/{name}" if parent_rel else name, None


def db_add_folder(rel, abs_dir):
    """Aggiunge all'indice una cartella appena creata, senza rileggere il NAS."""
    folders, photos = [], []
    for dirpath, _, filenames in os.walk(abs_dir):
        inside = os.path.relpath(dirpath, abs_dir).replace("\\", "/")
        path = rel if inside == "." else f"{rel}/{inside}"
        parent, _, name = path.rpartition("/")
        folders.append((path, parent, name))
        photos.extend(
            (f"{path}/{f}", path, f) for f in filenames if Path(f).suffix.lower() in MEDIA_EXTENSIONS
        )
    conn = get_db()
    with conn:
        conn.executemany("INSERT OR REPLACE INTO folders(path, parent, name) VALUES (?, ?, ?)", folders)
        conn.executemany("INSERT OR REPLACE INTO photos(path, folder, name) VALUES (?, ?, ?)", photos)
    conn.close()


@app.route("/api/folder/create", methods=["POST"])
def api_folder_create():
    data = request.get_json(silent=True) or {}
    target, rel, error = new_folder_target(data.get("path"), data.get("name"))
    if error:
        return error_response(error, 400)
    try:
        target.mkdir()
    except OSError as exc:
        return error_response(f"Impossibile creare la cartella: {exc}", 500)
    record_tree_change(db_add_folder, rel, target)
    return jsonify({"path": rel})


@app.route("/api/import/zips")
def api_import_zips():
    zips = []
    if DOWNLOADS_DIR.is_dir():
        for path in DOWNLOADS_DIR.iterdir():
            if path.suffix.lower() != ".zip":
                continue
            try:
                if not path.is_file():
                    continue
                info = path.stat()
            except OSError:
                continue  # un file illeggibile non deve nascondere gli altri
            zips.append({
                "file": path.name,
                "size": info.st_size,
                "modified": info.st_mtime,
                "suggestedName": suggested_folder_name(path.stem),
            })
    zips.sort(key=lambda z: z["modified"], reverse=True)
    return jsonify(zips)


def flatten_zip_paths(members):
    """Toglie le cartelle che nello zip "avvolgono" tutte le foto, cosi'
    finiscono direttamente nella cartella scelta. Le eventuali sottocartelle
    diverse fra loro restano."""
    media = [m for m in members if Path(m.filename).suffix.lower() in MEDIA_EXTENSIONS]
    folders = [m.filename.split("/")[:-1] for m in (media or members)]
    common = os.path.commonprefix(folders)  # confronta cartella per cartella
    if not common:
        return
    prefix = "/".join(common) + "/"
    for member in members:
        if member.filename.startswith(prefix):
            member.filename = member.filename[len(prefix):]
        else:  # file di contorno (es. .json) fuori dalle cartelle delle foto
            member.filename = member.filename.split("/")[-1]


def import_zip_worker(zip_path, target, rel):
    created = False
    try:
        with zipfile.ZipFile(zip_path) as zf:
            members = [
                m for m in zf.infolist() if not m.is_dir() and not m.filename.startswith("__MACOSX/")
            ]
            flatten_zip_paths(members)
            IMPORT_STATUS["total"] = len(members)
            target.mkdir()
            created = True
            # extract() scarta da solo i percorsi che uscirebbero dalla
            # cartella, e controlla l'integrita' di ogni file che copia.
            for number, member in enumerate(members, 1):
                zf.extract(member, target)
                IMPORT_STATUS["done"] = number
        record_tree_change(db_add_folder, rel, target)
    except Exception as exc:  # zip rotto, NAS che cade, disco pieno...
        # La cartella l'abbiamo creata noi adesso: si toglie, lo zip resta.
        if created:
            shutil.rmtree(target, ignore_errors=True)
        IMPORT_STATUS.update(error=f"Caricamento non riuscito: {exc}", running=False)
        return
    try:
        zip_path.unlink()
    except OSError as exc:
        IMPORT_STATUS["warning"] = f"Foto caricate, ma lo zip è rimasto in Download: {exc}"
    IMPORT_STATUS.update(path=rel, running=False)


@app.route("/api/import/start", methods=["POST"])
def api_import_start():
    data = request.get_json(silent=True) or {}
    filename = data.get("file") or ""
    zip_path = DOWNLOADS_DIR / filename
    if Path(filename).name != filename or zip_path.suffix.lower() != ".zip" or not zip_path.is_file():
        return error_response("File zip non trovato in Download", 404)
    with IMPORT_LOCK:
        if IMPORT_STATUS["running"]:
            return error_response("C'è già un caricamento in corso", 409)
        target, rel, error = new_folder_target(data.get("destPath"), data.get("name"))
        if error:
            return error_response(error, 400)
        IMPORT_STATUS.update(running=True, done=0, total=0, error=None, warning=None, path=None)
    threading.Thread(target=import_zip_worker, args=(zip_path, target, rel), daemon=True).start()
    return jsonify({"ok": True})


@app.route("/api/import/status")
def api_import_status():
    return jsonify(IMPORT_STATUS)


# ---------------------------------------------------------------------------
# Avvio
# ---------------------------------------------------------------------------

def running_instance_version():
    """Versione dell'istanza gia' in ascolto sulla porta, o None se non c'e'."""
    try:
        with urllib.request.urlopen(f"http://{HOST}:{PORT}/api/ping", timeout=1) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("app") == APP_ID:
                return data.get("version", "?")
    except Exception:
        pass
    return None


def show_blocking_message(title, message):
    """Mostra un messaggio anche senza console (l'exe usa --noconsole)."""
    try:
        import tkinter
        from tkinter import messagebox

        root = tkinter.Tk()
        root.withdraw()
        messagebox.showerror(title, message)
        root.destroy()
    except Exception:
        print(message)


def main():
    url = f"http://{HOST}:{PORT}/"

    running_version = running_instance_version()
    if running_version is not None:
        if running_version == APP_VERSION:
            # E' gia' aperta un'altra copia della STESSA versione: non
            # avviarne una seconda (darebbe solo errori di porta occupata),
            # apri solo il browser sull'istanza gia' attiva.
            webbrowser.open(url)
        else:
            # E' rimasta accesa in background una versione diversa (spesso
            # invisibile, senza finestra, se lanciata come .exe): meglio
            # avvisare chiaramente che far finta di niente e mostrare
            # sempre codice vecchio senza che nessuno se ne accorga.
            show_blocking_message(
                "Picasa Foto Viewer",
                "È rimasta accesa in background una versione precedente del programma "
                f"(v{running_version}, questa e' v{APP_VERSION}).\n\n"
                "Chiudila con \"Esci\" dall'icona vicino all'orologio, poi riapri "
                "questo programma.",
            )
        return

    if not NAS_ROOT.is_dir():
        print(f"ATTENZIONE: non trovo la cartella del NAS: {NAS_ROOT}")

    # Il server parte subito con l'indice che c'e'; il NAS viene riletto in
    # sottofondo e poi si creano le sole miniature mancanti.
    if NAS_ROOT.is_dir():
        INDEX_STATUS["running"] = True
        threading.Thread(target=refresh_then_precache, daemon=True).start()

    # In background: se Immich non e' configurato, e' lento o non e'
    # raggiungibile in questo momento, l'avvio dell'app non deve MAI
    # aspettarlo (era proprio questo il bug che rallentava tutto).
    refresh_immich_albums_async()

    threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    # threaded=True: senza, il server gestisce una richiesta alla volta,
    # quindi aprendo una cartella con tante foto le miniature venivano
    # generate in fila una dopo l'altra invece che in parallelo.
    if TRAY_AVAILABLE:
        # Il server gira in un thread "daemon": se l'icona nella barra
        # delle applicazioni viene chiusa (Esci), il processo termina
        # subito, niente resta acceso in background senza che si veda.
        server_thread = threading.Thread(
            target=lambda: app.run(host=HOST, port=PORT, debug=False, use_reloader=False, threaded=True),
            daemon=True,
        )
        server_thread.start()
        run_tray(url)
    else:
        app.run(host=HOST, port=PORT, debug=False, use_reloader=False, threaded=True)


def build_tray_icon_image():
    icon_file = Path(app.root_path) / "static" / "picasa.ico"
    if icon_file.is_file():
        return Image.open(icon_file)
    size = 64
    img = Image.new("RGB", (size, size), (15, 17, 21))
    draw = ImageDraw.Draw(img)
    draw.ellipse((6, 6, size - 6, size - 6), fill=(91, 140, 255))
    draw.ellipse((18, 18, size - 18, size - 18), fill=(15, 17, 21))
    return img


def run_tray(url):
    def on_open(icon, item):
        webbrowser.open(url)

    def on_quit(icon, item):
        icon.stop()
        # icon.stop() da solo a volte non basta a far tornare icon.run():
        # se qualcosa nella notifica di Windows resta appeso, il processo
        # (e il server Flask nel thread in background) restava vivo senza
        # finestra visibile. os._exit(0) chiude tutto, subito, senza
        # aspettare nessuno.
        os._exit(0)

    menu = pystray.Menu(
        pystray.MenuItem("Apri Picasa Foto Viewer", on_open, default=True),
        pystray.MenuItem("Esci", on_quit),
    )
    icon = pystray.Icon(APP_ID, build_tray_icon_image(), "Picasa Foto Viewer", menu)
    icon.run()


if __name__ == "__main__":
    main()
