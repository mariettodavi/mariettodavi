@echo off
title Picasa Foto Viewer - Installazione/Aggiornamento

REM Cartella FISSA: il programma vive SEMPRE qui, qualunque sia la
REM cartella da cui lanci questo file (Desktop, Download, ovunque).
REM Cosi' non si creano piu' copie sparse in posti diversi e non si
REM perde mai il filo di "qual e' quella giusta".
REM E' dentro il profilo utente (non in C:\ direttamente) apposta:
REM ogni account Windows normale ha sempre il permesso di scrivere qui,
REM senza bisogno di "Esegui come amministratore".
set "TARGET_DIR=%USERPROFILE%\PicasaFotoViewer\"
set "ZIP_URL=https://github.com/mariettodavi/mariettodavi/archive/refs/heads/claude/nuovo-progetto-foto-picasa-4d56p7.zip"
set "WORK_DIR=%TEMP%\picasa_update_%RANDOM%"
set "ZIP_FILE=%WORK_DIR%\update.zip"
set "DESKTOP=%USERPROFILE%\Desktop"

echo ============================================
echo   Picasa Foto Viewer - Installazione/Aggiornamento
echo ============================================
echo.
echo Il programma vive sempre in: %TARGET_DIR%
echo (non importa da dove hai lanciato questo file)
echo.

echo [1/6] Chiudo l'app se e' in esecuzione...
taskkill /IM PicasaFotoViewer.exe /F >nul 2>&1
REM Un momento perche' Windows rilasci il file del programma appena chiuso.
ping -n 3 127.0.0.1 >nul

mkdir "%TARGET_DIR%" 2>nul
if not exist "%TARGET_DIR%" (
    echo.
    echo ============================================
    echo   ERRORE: non riesco a creare la cartella
    echo   %TARGET_DIR%
    echo ============================================
    echo Prova a fare click destro su questo file e scegliere
    echo "Esegui come amministratore", poi riprova.
    pause
    exit /b 1
)

mkdir "%WORK_DIR%" 2>nul

echo [2/6] Scarico l'ultima versione da GitHub...
powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; try { Invoke-WebRequest -Uri '%ZIP_URL%' -OutFile '%ZIP_FILE%' -UseBasicParsing } catch { exit 1 }"
if not exist "%ZIP_FILE%" (
    echo.
    echo ERRORE: il download non e' riuscito. Controlla la connessione internet e riprova.
    pause
    exit /b 1
)

echo [3/6] Estraggo i file scaricati...
powershell -NoProfile -Command "Expand-Archive -Path '%ZIP_FILE%' -DestinationPath '%WORK_DIR%\extracted' -Force"

set "SOURCE_DIR="
for /d %%D in ("%WORK_DIR%\extracted\*") do set "SOURCE_DIR=%%D\picasa-foto-viewer"

if not exist "%SOURCE_DIR%" (
    echo.
    echo ERRORE: non trovo la cartella picasa-foto-viewer nello zip scaricato.
    pause
    exit /b 1
)

echo [4/6] Controllo se ci sono dati da versioni vecchie da salvare prima di pulire...
set "OLD_DIST=%TARGET_DIR%dist"
set "NEW_DATA_DIR=%LOCALAPPDATA%\PicasaFotoViewer"
if exist "%OLD_DIST%\config.json" if not exist "%NEW_DATA_DIR%\config.json" (
    mkdir "%NEW_DATA_DIR%" 2>nul
    move "%OLD_DIST%\config.json" "%NEW_DATA_DIR%\config.json" >nul
    echo   - trovato e salvato config.json da una versione precedente
)
if exist "%OLD_DIST%\index.db" if not exist "%NEW_DATA_DIR%\index.db" (
    mkdir "%NEW_DATA_DIR%" 2>nul
    move "%OLD_DIST%\index.db" "%NEW_DATA_DIR%\index.db" >nul
    echo   - trovato e salvato index.db da una versione precedente
)
if exist "%OLD_DIST%\thumb_cache" if not exist "%NEW_DATA_DIR%\thumb_cache" (
    mkdir "%NEW_DATA_DIR%" 2>nul
    move "%OLD_DIST%\thumb_cache" "%NEW_DATA_DIR%\thumb_cache" >nul
    echo   - trovata e salvata la cache miniature da una versione precedente
)
if exist "%OLD_DIST%\perf.log" if not exist "%NEW_DATA_DIR%\perf.log" (
    mkdir "%NEW_DATA_DIR%" 2>nul
    move "%OLD_DIST%\perf.log" "%NEW_DATA_DIR%\perf.log" >nul
)

echo Sostituisco i file del programma con quelli nuovi...
if exist "%TARGET_DIR%build" rmdir /s /q "%TARGET_DIR%build"
del /q "%TARGET_DIR%*.spec" >nul 2>&1

REM robocopy invece di xcopy: xcopy continuava a rompersi con
REM "Numero di parametri non valido" con questi percorsi, senza un modo
REM affidabile di verificarne il motivo esatto. robocopy e' incluso in
REM tutte le versioni moderne di Windows, gestisce meglio le virgolette,
REM e puo' escludere aggiorna.bat per nome (/XF) senza bisogno di un file
REM di elenco esclusioni separato: cosi' non tocca mai se stesso mentre
REM e' in esecuzione.
REM Nota: il codice di uscita di robocopy NON segue la convenzione
REM normale (0 = successo): 0-7 sono tutti forme di successo. Per questo
REM il controllo vero non e' sul codice di uscita, ma subito dopo,
REM verificando che app.py sia stato copiato per davvero.
set "TARGET_DIR_DEST=%TARGET_DIR:~0,-1%"
robocopy "%SOURCE_DIR%" "%TARGET_DIR_DEST%" /E /XF aggiorna.bat >nul

rmdir /s /q "%WORK_DIR%" 2>nul

if not exist "%TARGET_DIR%app.py" (
    echo.
    echo ============================================
    echo   ERRORE: la copia dei file non e' riuscita
    echo ============================================
    echo Non trovo app.py dentro %TARGET_DIR%
    echo Nessuna icona verra' creata/modificata sul Desktop.
    pause
    exit /b 1
)

echo [5/6] Ricompilo l'eseguibile (puo' richiedere qualche minuto)...
echo.
REM Il programma vecchio si mette da parte, non si cancella: se la
REM compilazione fallisce torna al suo posto e si puo' continuare a usarlo.
set "EXE=%TARGET_DIR%dist\PicasaFotoViewer.exe"
set "EXE_OLD=%TARGET_DIR%dist\PicasaFotoViewer.vecchio.exe"
if exist "%EXE%" move /y "%EXE%" "%EXE_OLD%" >nul
if exist "%EXE%" (
    echo.
    echo ERRORE: il programma e' ancora aperto. Chiudilo con Esci e riprova.
    pause
    exit /b 1
)

call "%TARGET_DIR%build_exe.bat" auto

if not exist "%EXE%" (
    if exist "%EXE_OLD%" move /y "%EXE_OLD%" "%EXE%" >nul
    echo.
    echo ============================================
    echo   ERRORE: la compilazione non e' riuscita
    echo ============================================
    echo Non trovo PicasaFotoViewer.exe dentro %TARGET_DIR%dist
    echo.
    echo Il motivo e' scritto qui sopra: manda quel testo a chi ti segue.
    echo La versione precedente, se c'era, e' stata rimessa al suo posto.
    pause
    exit /b 1
)

echo [6/6] Sistemo le icone sul Desktop...
powershell -NoProfile -Command "$w = New-Object -ComObject WScript.Shell; $s1 = $w.CreateShortcut('%DESKTOP%\Picasa Foto Viewer.lnk'); $s1.TargetPath = '%TARGET_DIR%dist\PicasaFotoViewer.exe'; $s1.WorkingDirectory = '%TARGET_DIR%dist'; $s1.Save(); $s2 = $w.CreateShortcut('%DESKTOP%\Aggiorna Picasa Foto Viewer.lnk'); $s2.TargetPath = '%TARGET_DIR%aggiorna.bat'; $s2.WorkingDirectory = '%TARGET_DIR%'; $s2.Save()"

echo.
echo ============================================
echo   Fatto!
echo ============================================
echo.
echo Sul Desktop trovi ora due icone, usa sempre e solo quelle,
echo non cercare piu' file dentro le cartelle:
echo.
echo   - "Picasa Foto Viewer"           per APRIRE il programma
echo   - "Aggiorna Picasa Foto Viewer"  per AGGIORNARLO in futuro
echo.
echo (I tuoi dati - indice, miniature, configurazione Immich - sono al
echo  sicuro: non stanno in questa cartella, quindi non sono stati toccati.)
pause
