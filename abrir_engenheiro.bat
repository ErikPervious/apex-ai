@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "MODE=iracing"
set "CHECK_ONLY=0"
set "EXTRA_ARGS="

:parse_args
if "%~1"=="" goto after_args
if /i "%~1"=="--mode" (
    set "MODE=%~2"
    shift
    shift
    goto parse_args
)
if /i "%~1"=="--check-only" (
    set "CHECK_ONLY=1"
    shift
    goto parse_args
)
set "EXTRA_ARGS=%EXTRA_ARGS% %1"
shift
goto parse_args

:after_args
title Apex AI — Engenheiro de Corrida (%MODE%)
echo ============================================================
echo   Apex AI — Verificando ambiente (modo: %MODE%)
echo ============================================================

:: 1. Verificar arquivos essenciais do projeto
if not exist "src\main.py" goto missing_project
if not exist "config\settings.yaml" goto missing_project
if not exist "requirements.txt" goto missing_project

:: 2. Verificar ambiente virtual (.venv)
if exist ".venv\Scripts\python.exe" goto check_python_ver

echo.
echo [AVISO] Ambiente virtual (.venv) nao encontrado nesta pasta.
set "SYS_PY="
where python >nul 2>&1
if not errorlevel 1 set "SYS_PY=python"
if not defined SYS_PY (
    where py >nul 2>&1
    if not errorlevel 1 set "SYS_PY=py -3"
)

if not defined SYS_PY (
    echo.
    echo [ERRO] Python 3.11+ nao encontrado no PATH do Windows.
    echo        1. Baixe em: https://www.python.org/downloads/
    echo        2. Na instalacao, marque a opcao "Add Python to PATH".
    echo        3. Depois abra este arquivo novamente.
    echo.
    if "%CHECK_ONLY%"=="0" pause
    exit /b 1
)

if "%CHECK_ONLY%"=="1" (
    echo [ERRO] Ambiente virtual .venv ausente. Execute: %SYS_PY% -m venv .venv
    exit /b 1
)

echo.
choice /c SN /m "Deseja criar a .venv e instalar as dependencias automaticamente agora"
if errorlevel 2 (
    echo.
    echo Para configurar manualmente, execute no PowerShell:
    echo   %SYS_PY% -m venv .venv
    echo   .\.venv\Scripts\pip.exe install -r requirements.txt
    echo.
    pause
    exit /b 1
)

echo.
echo [INFO] Criando ambiente virtual .venv...
%SYS_PY% -m venv .venv
if errorlevel 1 (
    echo [ERRO] Falha ao criar o ambiente virtual .venv.
    pause
    exit /b 1
)
echo [INFO] Instalando dependencias de requirements.txt...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERRO] Falha ao instalar dependencias. Verifique sua conexao com a internet.
    pause
    exit /b 1
)

:check_python_ver
:: 3. Verificar versao do Python (>= 3.11) e dependencias obrigatorias
".venv\Scripts\python.exe" -m src.preflight
set "PREFLIGHT_RC=%errorlevel%"
if "%PREFLIGHT_RC%"=="0" goto check_env
if "%PREFLIGHT_RC%"=="1" (
    echo        Recrie a pasta .venv usando Python 3.11 ou superior.
    echo.
    if "%CHECK_ONLY%"=="0" pause
    exit /b 1
)

echo.
if "%CHECK_ONLY%"=="1" exit /b 1

choice /c SN /m "Deseja instalar as dependencias faltantes agora"
if errorlevel 2 (
    echo.
    echo Execute manualmente: .\.venv\Scripts\pip.exe install -r requirements.txt
    echo.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERRO] Falha ao instalar dependencias.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m src.preflight
if errorlevel 1 (
    echo [ERRO] Ainda ha pendencias no ambiente. Verifique as mensagens acima.
    pause
    exit /b 1
)

:check_env
if not exist ".env" (
    echo [AVISO] Arquivo .env nao encontrado. O Apex AI funcionara em modo local sem Gemini.
    echo         Para ativar o estrategista Gemini, copie .env.example para .env e adicione sua chave.
)

echo [OK] Tudo pronto.
if "%CHECK_ONLY%"=="1" exit /b 0

echo Iniciando Apex AI em modo %MODE%...
echo.
set "PYTHONFAULTHANDLER=1"
".venv\Scripts\python.exe" -X faulthandler -m src.main --mode %MODE% %EXTRA_ARGS%
set "EXIT_CODE=%errorlevel%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo [ERRO] O aplicativo encerrou com codigo %EXIT_CODE%. Veja a mensagem acima.
    pause
)
exit /b %EXIT_CODE%

:missing_project
echo.
echo [ERRO] Arquivos do projeto nao encontrados nesta pasta (%~dp0).
echo        Mantenha este arquivo .bat na pasta raiz do repositorio Apex AI.
echo.
if "%CHECK_ONLY%"=="0" pause
exit /b 1
