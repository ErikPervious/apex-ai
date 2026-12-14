@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -m src.main --mode iracing
if errorlevel 1 (
    echo.
    echo [ERRO] O aplicativo encerrou com erro. Veja a mensagem acima.
    pause
)
