@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

rem ---- configuracao deste sistema ----
set "NOME=RelatorioAtividades"
set "PREFIXO=Relatorio Thermic"
set "PIPS=flask waitress reportlab"
set "ARQUIVOS="app.py" "auth.py" "auditoria.py" "index.html" "pecas_iniciais.json" "LogoThermic.png" "LogoThermic.ico""

rem ---- proxima versao: maior "%PREFIXO% V1.X" desta pasta + 1 ----
set /a ULTIMA=0
for /d %%d in ("%PREFIXO% V1.*") do (
    set "N=%%~nxd"
    set "N=!N:%PREFIXO% V1.=!"
    set /a NUM=!N! 2>nul
    if "!NUM!"=="!N!" if !NUM! GTR !ULTIMA! set /a ULTIMA=!NUM!
)
set /a PROXIMA=ULTIMA+1
set "VERSAO=1.%PROXIMA%"
set "DESTINO=%PREFIXO% V%VERSAO%"
set "TEMPORARIO=%TEMP%\pyinstaller_%NOME%"

echo.
echo Gerando %NOME%.exe na pasta "%DESTINO%" (ultima versao: V1.%ULTIMA%)
echo.

where py >nul 2>nul
if %errorlevel%==0 (set PY=py) else (set PY=python)
%PY% -m pip install -q %PIPS% pyinstaller
if errorlevel 1 goto erro

rem build e .spec vao para a pasta temporaria; o .exe vai direto para a pasta da versao
%PY% -m PyInstaller --onefile --noconfirm --clean --name "%NOME%" --distpath "%DESTINO%" --workpath "%TEMPORARIO%" --specpath "%TEMPORARIO%" app.py
if errorlevel 1 goto erro

rem copia os arquivos que o programa precisa (e o codigo desta versao)
for %%f in (%ARQUIVOS%) do (
    if exist "%%~f" (copy /y "%%~f" "%DESTINO%\" >nul) else (echo ATENCAO: %%~f nao encontrado)
)

call :limpar
echo.
echo Pronto: "%DESTINO%\%NOME%.exe"
echo Os dados (.db) NAO foram copiados: o programa usa o banco que estiver na pasta onde ele rodar.
pause
exit /b 0

:erro
call :limpar
echo.
echo ERRO ao gerar o executavel. Veja as mensagens acima.
pause
exit /b 1

:limpar
rem apaga o que o PyInstaller deixa para tras
if exist "%TEMPORARIO%" rmdir /s /q "%TEMPORARIO%"
if exist "build" rmdir /s /q "build"
if exist "dist" rmdir /s /q "dist"
if exist "__pycache__" rmdir /s /q "__pycache__"
if exist "%NOME%.spec" del /q "%NOME%.spec"
exit /b 0
