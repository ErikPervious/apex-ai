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
echo [INFO] Primeira execucao detectada: preparando ambiente do Apex AI...
set "SYS_PY="
where py >nul 2>&1
if errorlevel 1 goto try_sys_python
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 set "SYS_PY=py -3"
if defined SYS_PY goto found_sys_python

:try_sys_python
where python >nul 2>&1
if errorlevel 1 goto missing_python
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 set "SYS_PY=python"

:found_sys_python
if not defined SYS_PY goto missing_python

if "%CHECK_ONLY%"=="1" (
    echo [ERRO] Ambiente virtual .venv ausente. Execute: %SYS_PY% -m venv .venv
    exit /b 1
)

echo [1/2] Criando ambiente isolado (.venv)...
%SYS_PY% -m venv .venv
if errorlevel 1 (
    echo.
    echo [ERRO] Falha ao criar o ambiente virtual .venv.
    echo        Tente reinstalar o Python 3.11+ em https://www.python.org/downloads/windows/
    pause
    exit /b 1
)
echo [2/2] Baixando e instalando componentes do Apex AI (isso so acontece na 1a vez)...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo [ERRO] Falha ao instalar dependencias. Verifique sua conexao com a internet e tente novamente.
    pause
    exit /b 1
)

:check_python_ver
:: 3. Verificar versao do Python (>= 3.11) e dependencias obrigatorias
".venv\Scripts\python.exe" -m src.preflight
set "PREFLIGHT_RC=%errorlevel%"
if "%PREFLIGHT_RC%"=="0" goto check_env
if "%PREFLIGHT_RC%"=="1" goto wrong_python_ver

echo.
if "%CHECK_ONLY%"=="1" exit /b 1

echo [INFO] Instalando dependencias que estao faltando...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERRO] Falha ao instalar dependencias. Verifique sua internet e tente novamente.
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
    echo [INFO] Nenhuma chave Gemini configurada ainda.
    echo        O app abrira normalmente em modo offline — voce pode colar sua chave
    echo        gratuita direto em Configuracoes ^> Inteligencia Artificial dentro do app!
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

:missing_python
echo.
echo ============================================================
echo   PYTHON 3.11+ NAO ENCONTRADO NO SEU COMPUTADOR
echo ============================================================
echo.
echo   Para rodar o Apex AI voce so precisa instalar o Python (gratis):
echo     1. Baixe o instalador oficial do Python 3.11 ou superior
echo     2. IMPORTANTE: na primeira tela do instalador, MARQUE a caixinha
echo        [x] "Add python.exe to PATH" la embaixo!
echo     3. Clique em "Install Now" e aguarde finalizar.
echo     4. Depois de instalar, abra este arquivo novamente com 2 cliques.
echo.
echo   Site oficial: https://www.python.org/downloads/windows/
echo.
if "%CHECK_ONLY%"=="1" exit /b 1
choice /c SN /m "Deseja abrir o site oficial do Python no navegador agora"
if not errorlevel 2 (
    start "" "https://www.python.org/downloads/windows/"
)
echo.
pause
exit /b 1

:wrong_python_ver
echo.
echo [ERRO] A pasta .venv foi criada com uma versao antiga do Python (menor que 3.11).
echo        1. Instale o Python 3.11 ou superior (marcando "Add python.exe to PATH").
echo        2. Apague a pasta ".venv" desta pasta e abra este arquivo novamente.
echo.
if "%CHECK_ONLY%"=="1" exit /b 1
choice /c SN /m "Deseja abrir o site oficial do Python para baixar a versao mais recente"
if not errorlevel 2 (
    start "" "https://www.python.org/downloads/windows/"
)
pause
exit /b 1

:missing_project
echo.
echo [ERRO] Arquivos do projeto nao encontrados nesta pasta (%~dp0).
echo        Extraia todos os arquivos do ZIP antes de abrir e mantenha este .bat
echo        na pasta principal do Apex AI.
echo.
if "%CHECK_ONLY%"=="0" pause
exit /b 1
