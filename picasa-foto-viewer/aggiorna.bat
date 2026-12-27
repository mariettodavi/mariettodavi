@echo off
title Picasa Foto Viewer - Installazione/Aggiornamento

REM Il programma vive SEMPRE in questa cartella, da qualunque posto si lanci
REM questo file. Non si crea nessun .exe: si avvia con Python (pythonw), cosi'
REM Windows e l'antivirus non hanno un programma sconosciuto da bloccare.
set "TARGET_DIR=%USERPROFILE%\PicasaFotoViewer\"
set "ZIP_URL=https://github.com/mariettodavi/mariettodavi/archive/refs/heads/claude/nuovo-progetto-foto-picasa-4d56p7.zip"
set "WORK_DIR=%TEMP%\picasa_update_%RANDOM%"
set "ZIP_FILE=%WORK_DIR%\update.zip"

echo ============================================
echo   Picasa Foto Viewer - Installazione/Aggiornamento
echo ============================================
echo.

echo [1/5] Chiudo il programma se e' aperto...
taskkill /IM PicasaFotoViewer.exe /F >nul 2>&1
REM Chiude solo chi sta usando la porta del viewer, non gli altri Python.
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }"

mkdir "%TARGET_DIR%" 2>nul
mkdir "%WORK_DIR%" 2>nul

echo [2/5] Scarico l'ultima versione...
powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; try { Invoke-WebRequest -Uri $env:ZIP_URL -OutFile $env:ZIP_FILE -UseBasicParsing } catch { exit 1 }"
if not exist "%ZIP_FILE%" (
    echo ERRORE: il download non e' riuscito. Controlla internet e riprova.
    goto fine
)
powershell -NoProfile -Command "Expand-Archive -Path $env:ZIP_FILE -DestinationPath (Join-Path $env:WORK_DIR 'extracted') -Force"
set "SOURCE_DIR="
for /d %%D in ("%WORK_DIR%\extracted\*") do set "SOURCE_DIR=%%D\picasa-foto-viewer"
if not exist "%SOURCE_DIR%\app.py" (
    echo ERRORE: il file scaricato non contiene il programma.
    goto fine
)

echo [3/5] Copio il programma...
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

set "TARGET_DIR_DEST=%TARGET_DIR:~0,-1%"
robocopy "%SOURCE_DIR%" "%TARGET_DIR_DEST%" /E /XF aggiorna.bat >nul
rmdir /s /q "%WORK_DIR%" 2>nul
if not exist "%TARGET_DIR%app.py" (
    echo ERRORE: la copia dei file non e' riuscita.
    goto fine
)

echo [4/5] Controllo Python...
call :cerca_python
if not defined PYEXE (
    echo Python non c'e': lo installo, ci vuole qualche minuto...
    winget install -e --id Python.Python.3.13 --scope user --silent --accept-package-agreements --accept-source-agreements
    call :cerca_python
)
if not defined PYEXE (
    echo.
    echo ERRORE: non riesco a installare Python da solo.
    echo Installalo da https://www.python.org/downloads/ e rilancia questo file.
    goto fine
)
echo Uso Python: %PYEXE%
"%PYEXE%" -m pip install --disable-pip-version-check -q -r "%TARGET_DIR%requirements.txt"
"%PYEXE%" -c "import flask, PIL, pystray"
if errorlevel 1 (
    echo ERRORE: le librerie non si sono installate. Manda il testo qui sopra.
    goto fine
)
set "PYW=%PYEXE:python.exe=pythonw.exe%"

REM ffmpeg serve per le anteprime dei video. Se non si installa, il resto
REM funziona lo stesso.
where ffmpeg >nul 2>&1
if errorlevel 1 if not exist "%LOCALAPPDATA%\Microsoft\WinGet\Links\ffmpeg.exe" (
    echo Installo ffmpeg per le anteprime dei video, ci vuole qualche minuto...
    winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements
)
del /q "%TARGET_DIR%dist\PicasaFotoViewer*.exe" >nul 2>&1

echo [5/5] Creo le icone sul Desktop e apro il programma...
powershell -NoProfile -Command "$d=$env:TARGET_DIR; $w=New-Object -ComObject WScript.Shell; $desk=[Environment]::GetFolderPath('Desktop'); $s=$w.CreateShortcut((Join-Path $desk 'Picasa Foto Viewer.lnk')); $s.TargetPath=$env:PYW; $s.Arguments='app.py'; $s.WorkingDirectory=$d; $s.IconLocation=(Join-Path $d 'static\picasa.ico'); $s.Save(); $a=$w.CreateShortcut((Join-Path $desk 'Aggiorna Picasa Foto Viewer.lnk')); $a.TargetPath=(Join-Path $d 'Installa Picasa Foto.bat'); $a.Arguments=''; $a.WorkingDirectory=$d; $a.IconLocation=(Join-Path $d 'static\picasa.ico'); $a.Save()"
start "" /d "%TARGET_DIR_DEST%" "%PYW%" app.py

echo.
echo ============================================
echo   Fatto!
echo ============================================
echo Sul Desktop ci sono le icone "Picasa Foto Viewer" (apre il programma)
echo e "Aggiorna Picasa Foto Viewer".

:fine
echo.
pause
exit /b 0

:cerca_python
REM Il comando "python" puo' portare all'avviso del Microsoft Store anche se
REM Python c'e': si cerca prima l'eseguibile vero.
set "PYEXE="
for %%V in (3.9 3.10 3.11 3.12 3.13 3.14 3.15) do if exist "%LOCALAPPDATA%\Python\pythoncore-%%V-64\python.exe" set "PYEXE=%LOCALAPPDATA%\Python\pythoncore-%%V-64\python.exe"
if not defined PYEXE for %%V in (39 310 311 312 313 314 315) do if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
if not defined PYEXE for /f "delims=" %%P in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%P"
if not defined PYEXE for /f "delims=" %%P in ('python -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%P"
exit /b 0
