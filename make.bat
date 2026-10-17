@echo off
rem Tik Manager 5 jobs on Windows: make help, make dev, make tests, make installer...
rem Every job runs packaging\make.py, which the Makefile runs too (docs\guide\packaging.md).
setlocal

set "MAKE_PY=%~dp0packaging\make.py"
if "%~1"=="" (set "JOB=help") else (set "JOB=")

rem The checkout's .venv once "make dev" made it, else the py launcher, else python.
rem The jobs run outside any ( ) block: %ERRORLEVEL% in a block is read before the block runs.
if exist "%~dp0.venv\Scripts\python.exe" goto venv
where py >nul 2>nul
if not errorlevel 1 goto launcher
where python >nul 2>nul
if not errorlevel 1 goto python
echo Python 3.11 or newer is needed: https://www.python.org/downloads/
exit /b 1

:venv
"%~dp0.venv\Scripts\python.exe" "%MAKE_PY%" %JOB% %*
exit /b %ERRORLEVEL%

:launcher
py -3 "%MAKE_PY%" %JOB% %*
exit /b %ERRORLEVEL%

:python
python "%MAKE_PY%" %JOB% %*
exit /b %ERRORLEVEL%
