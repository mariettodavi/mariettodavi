@echo off
title Installazione Picasa Foto Viewer
set "DIR=%USERPROFILE%\PicasaFotoViewer"
set "DATI=%LOCALAPPDATA%\PicasaFotoViewer"
mkdir "%DIR%" 2>nul
mkdir "%DATI%" 2>nul

REM Se accanto a questo file c'e' config.json (collegamento a Immich) lo
REM copia, senza mai sostituirne uno gia' presente.
if exist "%~dp0config.json" if not exist "%DATI%\config.json" copy "%~dp0config.json" "%DATI%\config.json" >nul

set "SCRIPT=%DIR%\aggiorna.bat"
set "URL=https://raw.githubusercontent.com/mariettodavi/mariettodavi/claude/nuovo-progetto-foto-picasa-4d56p7/picasa-foto-viewer/aggiorna.bat"
powershell -NoProfile -Command "try { Invoke-WebRequest -Uri $env:URL -OutFile $env:SCRIPT -UseBasicParsing } catch { exit 1 }"
if errorlevel 1 (
    echo ERRORE: il download non e' riuscito. Controlla internet e riprova.
    pause
    exit /b 1
)
REM Su una sola riga: lo script puo' riscrivere questo file mentre gira.
call "%SCRIPT%" & exit /b
