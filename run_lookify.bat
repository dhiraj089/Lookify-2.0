@echo off
setlocal EnableDelayedExpansion

rem Resolve project root safely (supports spaces and parentheses in paths)
set "PROJECT_ROOT=%~dp0"
if "!PROJECT_ROOT:~-1!"=="\" set "PROJECT_ROOT=!PROJECT_ROOT:~0,-1!"

pushd "!PROJECT_ROOT!" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Could not switch to project directory: "!PROJECT_ROOT!"
    exit /b 1
)

echo ========================================================
echo    LOOKIFY - AI FASHION STUDIO LAUNCHER
echo ========================================================
echo Project Root: "!PROJECT_ROOT!"
echo.

set "VENV_PYTHON=!PROJECT_ROOT!\.venv\Scripts\python.exe"
set "FLASK_APP=!PROJECT_ROOT!\Frontend\server.py"
set "STREAMLIT_APP=!PROJECT_ROOT!\app.py"
set "GATEWAY_APP=!PROJECT_ROOT!\gateway.py"

if not exist "!VENV_PYTHON!" (
    echo [ERROR] Virtual environment Python not found at:
    echo         "!VENV_PYTHON!"
    echo         Create it with: py -3.11 -m venv .venv ^&^& .venv\Scripts\python.exe -m pip install -r requirements.txt
    popd
    exit /b 1
)

if not exist "!FLASK_APP!" (
    echo [ERROR] Flask backend not found at: "!FLASK_APP!"
    popd
    exit /b 1
)

if not exist "!STREAMLIT_APP!" (
    echo [ERROR] Streamlit app not found at: "!STREAMLIT_APP!"
    popd
    exit /b 1
)

if not exist "!GATEWAY_APP!" (
    echo [ERROR] Unified gateway not found at: "!GATEWAY_APP!"
    popd
    exit /b 1
)

set "FORCE_RESTART=0"
if /I "%~1"=="--restart" set "FORCE_RESTART=1"
if /I "%~1"=="-r" set "FORCE_RESTART=1"

if "!FORCE_RESTART!"=="1" (
    echo [INFO] Restart requested: stopping existing Lookify listeners on ports 8000, 8001, and 8501...
    for /f "tokens=5" %%a in ('netstat -ano ^| findstr /R /C:":8000 .*LISTENING"') do (
        taskkill /F /PID %%a >nul 2>&1
    )
    for /f "tokens=5" %%a in ('netstat -ano ^| findstr /R /C:":8001 .*LISTENING"') do (
        taskkill /F /PID %%a >nul 2>&1
    )
    for /f "tokens=5" %%a in ('netstat -ano ^| findstr /R /C:":8501 .*LISTENING"') do (
        taskkill /F /PID %%a >nul 2>&1
    )
    timeout /t 2 /nobreak >nul
)

rem Unified-origin environment configuration
set "LOOKIFY_UNIFIED_ORIGIN=true"
set "LOOKIFY_STUDIO_URL=/studio"
set "LOOKIFY_FLASK_INTERNAL_URL=http://127.0.0.1:8001"
set "LOOKIFY_STREAMLIT_INTERNAL_URL=http://127.0.0.1:8501"
set "LOOKIFY_PUBLIC_URL="
set "GATEWAY_HOST=0.0.0.0"
set "GATEWAY_PORT=8000"

rem Check if Port 8001 (Internal Flask) is already occupied
set "PORT8001_BUSY=0"
for /f "tokens=5" %%a in ('netstat -ano ^| findstr /R /C:":8001 .*LISTENING"') do set "PORT8001_BUSY=1"

if "!PORT8001_BUSY!"=="1" (
    echo [WARN] Port 8001 is already in use. Skipping internal Flask startup.
) else (
    echo [1/3] Starting Internal Flask Storefront ^& Business API ^(127.0.0.1:8001^)...
    set "FLASK_HOST=127.0.0.1"
    set "FLASK_PORT=8001"
    start "Lookify - Flask Internal (8001)" /D "!PROJECT_ROOT!" "!VENV_PYTHON!" "!FLASK_APP!"
)

rem Check if Port 8501 (Internal Streamlit) is already occupied
set "PORT8501_BUSY=0"
for /f "tokens=5" %%a in ('netstat -ano ^| findstr /R /C:":8501 .*LISTENING"') do set "PORT8501_BUSY=1"

if "!PORT8501_BUSY!"=="1" (
    echo [WARN] Port 8501 is already in use. Skipping internal Streamlit startup.
) else (
    echo [2/3] Starting Internal Streamlit AI Studio ^(127.0.0.1:8501/studio^)...
    start "Lookify - Streamlit AI Studio (8501)" /D "!PROJECT_ROOT!" "!VENV_PYTHON!" -m streamlit run "!STREAMLIT_APP!" --server.port 8501 --server.address 127.0.0.1 --server.baseUrlPath studio --server.headless true --server.enableCORS false
)

rem Check if Port 8000 (Unified Gateway) is already occupied
set "PORT8000_BUSY=0"
for /f "tokens=5" %%a in ('netstat -ano ^| findstr /R /C:":8000 .*LISTENING"') do set "PORT8000_BUSY=1"

if "!PORT8000_BUSY!"=="1" (
    echo [WARN] Port 8000 is already in use. Skipping Gateway startup. ^(Run "run_lookify.bat --restart" to reload updated code.^)
) else (
    echo [3/3] Starting Unified Reverse Proxy Gateway ^(0.0.0.0:8000^)...
    start "Lookify - Unified Gateway (8000)" /D "!PROJECT_ROOT!" "!VENV_PYTHON!" "!GATEWAY_APP!"
)

echo.
echo Waiting for services to initialize...
timeout /t 6 /nobreak >nul

set "GATEWAY_OK=0"
for /f "tokens=5" %%a in ('netstat -ano ^| findstr /R /C:":8000 .*LISTENING"') do set "GATEWAY_OK=1"

set "FLASK_OK=0"
for /f "tokens=5" %%a in ('netstat -ano ^| findstr /R /C:":8001 .*LISTENING"') do set "FLASK_OK=1"

set "STREAMLIT_OK=0"
for /f "tokens=5" %%a in ('netstat -ano ^| findstr /R /C:":8501 .*LISTENING"') do set "STREAMLIT_OK=1"

set "LAN_IP="
for /f "usebackq delims=" %%i in (`"!VENV_PYTHON!" -c "import socket; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.connect(('8.8.8.8',80)); print(s.getsockname()[0]); s.close()" 2^>nul`) do set "LAN_IP=%%i"

echo.
if "!GATEWAY_OK!"=="1" (
    echo [OK] Unified Gateway is listening on Port 8000
) else (
    echo [ERROR] Unified Gateway did NOT start on Port 8000. Check the Gateway window for errors.
)

if "!FLASK_OK!"=="1" (
    echo [OK] Internal Flask Storefront is listening on Port 8001
) else (
    echo [ERROR] Internal Flask Storefront did NOT start on Port 8001.
)

if "!STREAMLIT_OK!"=="1" (
    echo [OK] Internal Streamlit AI Studio is listening on Port 8501
) else (
    echo [WARN] Streamlit AI Studio is still starting or failed on Port 8501.
)

echo.
echo ========================================================
echo    LOOKIFY UNIFIED APPLICATION URLS
echo ========================================================
echo   Main Website          : http://localhost:8000
echo   Login / Sign In       : http://localhost:8000/signin.html
echo   Storefront            : http://localhost:8000/index.html
echo   AI Fashion Stylist    : http://localhost:8000/chatbot.html
echo   AI Fashion Recommender: http://localhost:8000/studio/
echo   Shopping Cart         : http://localhost:8000/studio/cart1
echo   Virtual Try-On        : http://localhost:8000/studio/tryon
if not "!LAN_IP!"=="" (
    echo --------------------------------------------------------
    echo   Same-Network Mobile   : http://!LAN_IP!:8000
    echo   Mobile AI Studio      : http://!LAN_IP!:8000/studio/
)
echo ========================================================
echo.

if "!GATEWAY_OK!"=="1" (
    start "" "http://localhost:8000/signin.html"
)

popd
endlocal
exit /b 0
