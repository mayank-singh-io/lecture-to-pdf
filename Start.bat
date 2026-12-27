@echo off
rem Double-click me, or drag a folder of lecture videos onto me.
setlocal DisableDelayedExpansion
set "L2P_ARG1=%~1"
set "APP=%~dp0"
setlocal EnableDelayedExpansion
set "L2P_CMDLINE=!cmdcmdline!"
for /f "delims=" %%A in ("!L2P_CMDLINE!") do endlocal & set "L2P_CMDLINE=%%A"
title Lecture videos to PDF
set "VENV=%APP%.venv"
set "VPY=%APP%.venv\Scripts\python.exe"
set "CHECK=import sys; sys.exit(not (3,11)<=sys.version_info[:2]<=(3,14))"
if not exist "%APP%playlist_to_pdf.py" goto not_extracted

"%VPY%" -c "%CHECK%" <nul >nul 2>&1 && goto packages
call :find_python <nul
if defined PY goto make_venv

echo Python 3.11 to 3.14 is needed and was not found.
set "WG=%L2P_WINGET%"
if not defined WG where winget >nul 2>&1 && set "WG=winget"
if not defined WG goto manual_python
set "ANSWER="
set /p "ANSWER=Install Python 3.14 now with winget? [y/N] "
if /i not "%ANSWER%"=="y" goto manual_python
call "%WG%" install -e --id Python.Python.3.14 --accept-source-agreements --accept-package-agreements
call :find_python
if not defined PY goto python_failed
echo Python is ready: "%PY%"

:make_venv
echo.
echo First-time setup: Python packages will be downloaded into the .venv folder here.
set "ANSWER="
set /p "ANSWER=Continue? [y/N] "
if /i not "%ANSWER%"=="y" goto declined
"%PY%" -m venv --clear "%VENV%"
if errorlevel 1 goto failed
goto install_packages

:packages
fc /b "%APP%requirements.txt" "%VENV%\installed.txt" <nul >nul 2>&1 && goto run
echo.
echo The Python packages are not fully installed yet.
set "ANSWER="
set /p "ANSWER=Download and install them now? [y/N] "
if /i not "%ANSWER%"=="y" goto declined

:install_packages
"%VPY%" -m pip install --disable-pip-version-check -r "%APP%requirements.txt" <nul
if errorlevel 1 goto failed
copy /y "%APP%requirements.txt" "%VENV%\installed.txt" >nul

:run
"%VPY%" "%APP%playlist_to_pdf.py" --wizard
set "CODE=%errorlevel%"
goto end

:find_python
set "PY="
set "LAUNCH=%L2P_PY%"
if not defined LAUNCH set "LAUNCH=py"
for %%V in (3.14 3.13 3.12 3.11) do for /f "delims=" %%P in ('%LAUNCH% -%%V -c "import sys; print(sys.executable)" 2^>nul') do call :try "%%P"
for /f "delims=" %%P in ('where python 2^>nul') do call :try "%%P"
for %%V in (314 313 312 311) do call :try "%LocalAppData%\Programs\Python\Python%%V\python.exe"
for %%V in (314 313 312 311) do call :try "%ProgramFiles%\Python%%V\python.exe"
exit /b 0

:try
if defined PY exit /b 0
"%~1" -c "%CHECK%" >nul 2>&1 || exit /b 0
set "PY=%~1"
exit /b 0

:not_extracted
echo playlist_to_pdf.py is missing. Extract the whole ZIP file first, then double-click Start.bat.
set "CODE=2"
goto end
:manual_python
echo Install Python 3.14 from https://www.python.org/downloads/ and double-click Start.bat again.
set "CODE=2"
goto end
:python_failed
echo Python still cannot be found. Close this window and double-click Start.bat again,
echo or install it from https://www.python.org/downloads/
set "CODE=2"
goto end
:declined
echo Nothing was installed.
set "CODE=2"
goto end
:failed
echo Setup failed. Check your internet connection and the messages above, then try again.
set "CODE=1"

:end
echo.
pause
rem "exit" (not "exit /b") so that "&" in a dragged folder name can never run as a command.
exit %CODE%
