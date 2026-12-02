@echo off
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (set PY=py) else (set PY=python)
%PY% -m pip install -q flask waitress pyinstaller
%PY% -m PyInstaller --onefile --name RelatorioAtividades app.py
echo.
echo Pronto: copie dist\RelatorioAtividades.exe para a pasta do sistema,
echo junto com index.html, pecas_iniciais.json, LogoThermic.png e LogoThermic.ico.
pause
