@echo off
cd /d %~dp0

REM Il comando "python" da solo non basta: su alcuni PC porta all'avviso del
REM Microsoft Store anche se Python e' installato. Si cerca quindi prima
REM l'eseguibile vero nelle cartelle standard, poi "py" e "python".
set "PY="
for %%V in (3.9 3.10 3.11 3.12 3.13 3.14 3.15) do if exist "%LOCALAPPDATA%\Python\pythoncore-%%V-64\python.exe" set PY="%LOCALAPPDATA%\Python\pythoncore-%%V-64\python.exe"
if not defined PY for %%V in (39 310 311 312 313 314 315) do if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
if not defined PY (
  py -3 -c "pass" >nul 2>&1
  if not errorlevel 1 set "PY=py -3"
)
if not defined PY (
  python -c "pass" >nul 2>&1
  if not errorlevel 1 set "PY=python"
)
if not defined PY (
  echo ERRORE: non trovo Python su questo PC.
  goto fine
)
echo Uso Python: %PY%

echo Installo le librerie necessarie per compilare (solo la prima volta)...
%PY% -m pip install --disable-pip-version-check -q -r requirements.txt pyinstaller
echo.
echo Creo PicasaFotoViewer.exe, un momento...
%PY% -m PyInstaller --noconfirm --onefile --noconsole --name PicasaFotoViewer ^
  --add-data "templates;templates" --add-data "static;static" ^
  app.py
echo.
if exist "dist\PicasaFotoViewer.exe" (
  echo Fatto! Trovi PicasaFotoViewer.exe dentro la cartella "dist".
  echo Da ora puoi spostare/rinominare quel file dove vuoi e usarlo
  echo direttamente con un doppio click, senza bisogno di Python.
) else (
  echo Qualcosa e' andato storto durante la creazione dell'eseguibile.
  echo Controlla i messaggi sopra per capire cosa e' successo.
)

:fine
REM Quando lo chiama aggiorna.bat non si ferma: c'e' gia' la sua pausa finale.
if not "%~1"=="auto" pause
