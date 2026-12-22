@echo off
rem Builds the Windows version of Escape the Hunter with PyInstaller (--onefile):
rem   dist\EscapeTheHunter.exe   the whole game in ONE file, no console window. Send just this file.
rem                              Create Room runs the server inside the game; Join Room lists the rooms
rem                              on the same Wi-Fi. Nobody types or sees an IP address.
rem The standalone server (python -m server.server) is only for development and is not built.
rem The version (Explorer > Properties > Details) comes from common\version.py via tools\make_version_info.py.
rem Usage: build.bat              (runs the tests first)
rem        build.bat --skip-tests
setlocal
cd /d "%~dp0"

rem Build only inside the project's own .venv: never install the pinned packages into the system Python.
set "VENV=%CD%\.venv"
set "PY=%VENV%\Scripts\python.exe"
if not exist "%VENV%\" (
    echo BUILD FAILED: no .venv folder in %CD%
    echo   Create it once with:  py -3.14 -m venv .venv    then run build.bat again.
    exit /b 1
)
if not exist "%PY%" (
    echo BUILD FAILED: %PY% is missing - the .venv is incomplete.
    echo   Repair it by hand; build.bat never deletes or recreates it.
    exit /b 1
)
"%PY%" -c "import os, sys; want = os.path.normcase(os.path.realpath(sys.argv[1])); got = os.path.normcase(os.path.realpath(sys.prefix)); sys.exit(0 if sys.prefix != sys.base_prefix and got == want else 1)" "%VENV%" || (
    echo BUILD FAILED: %PY% does not run from this project's .venv ^(or cannot start^).
    exit /b 1
)
rem pip refuses to install anything outside a virtual environment, as a second guard
set "PIP_REQUIRE_VIRTUALENV=true"
echo Using %PY%

rem The game's icon: assets\icon.ico on the .exe, assets\icon_256.png bundled for the game window
if not exist "assets\icon.ico" (
    echo BUILD FAILED: assets\icon.ico is missing
    exit /b 1
)
if not exist "assets\icon_256.png" (
    echo BUILD FAILED: assets\icon_256.png is missing
    exit /b 1
)

echo [1/4] Installing the game and build requirements...
"%PY%" -m pip install --quiet -r requirements.txt -r requirements-build.txt || goto :failed

if /i "%~1"=="--skip-tests" (
    echo [2/4] Tests skipped
) else (
    echo [2/4] Running the tests...
    "%PY%" -m pytest -q || goto :failed
)

echo [3/4] Removing the old build output...
if exist "dist\EscapeTheHunter\" rmdir /s /q "dist\EscapeTheHunter"
if exist "dist\EscapeServer\" rmdir /s /q "dist\EscapeServer"
if exist "dist\EscapeTheHunter_Windows.zip" del /q "dist\EscapeTheHunter_Windows.zip"
if exist "dist\EscapeServer_Windows.zip" del /q "dist\EscapeServer_Windows.zip"
if exist "dist\EscapeTheHunter.exe" del /q "dist\EscapeTheHunter.exe"
if exist "dist\EscapeTheHunter.exe" (
    echo BUILD FAILED: dist\EscapeTheHunter.exe is in use - close the game first
    exit /b 1
)

echo [4/4] Building dist\EscapeTheHunter.exe (one file)...
"%PY%" -m tools.make_version_info "build\version_info.txt" || goto :failed
"%PY%" -m PyInstaller --noconfirm --clean --log-level WARN --onefile --noconsole --name EscapeTheHunter ^
    --icon "%CD%\assets\icon.ico" ^
    --version-file "%CD%\build\version_info.txt" ^
    --paths "%CD%" --add-data "%CD%\client\assets;client\assets" ^
    --add-data "%CD%\assets\icon_256.png;assets" ^
    --exclude-module tkinter --exclude-module pytest ^
    --distpath dist --workpath build\work --specpath build ^
    packaging\run_client.py || goto :failed

echo.
echo Done: dist\EscapeTheHunter.exe
exit /b 0

:failed
echo.
echo BUILD FAILED (see the messages above)
exit /b 1
