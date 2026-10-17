@echo off
rem Tik Manager 5 jobs on Windows: make help, make setup, make check, make installer...
rem Every job runs packaging\make.py, which the Makefile runs too (docs\guide\packaging.md).
setlocal

set "MAKE_PY=%~dp0packaging\make.py"
if "%~1"=="" (set "JOB=help") else (set "JOB=")

rem The checkout's .venv once "make setup" made it, else the py launcher, else python.
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" "%MAKE_PY%" %JOB% %*
    exit /b %ERRORLEVEL%
)
where py >nul 2>nul
if not errorlevel 1 (
    py -3 "%MAKE_PY%" %JOB% %*
    exit /b %ERRORLEVEL%
)
where python >nul 2>nul
if not errorlevel 1 (
    python "%MAKE_PY%" %JOB% %*
    exit /b %ERRORLEVEL%
)
echo Python 3.11 or newer is needed: https://www.python.org/downloads/
exit /b 1
