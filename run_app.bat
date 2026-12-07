@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo Starting Academic Advisor...

REM The app reads DATABASE_URL from .env. Clear any Windows-level value so it
REM cannot silently override the project's .env file.
set "DATABASE_URL="
set "GOOGLE_API_KEY="
set "GEMINI_API_KEY="

REM Prefer Python 3.11, which is the project's known working environment.
set "PYTHON_CMD="
where py >nul 2>&1
if not errorlevel 1 (
    py -3.11 -c "import sys" >nul 2>&1
    if not errorlevel 1 set "PYTHON_CMD=py -3.11"
)

if not defined PYTHON_CMD (
    if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" (
        set PYTHON_CMD="%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
    )
)

if not defined PYTHON_CMD (
    for /f "delims=" %%P in ('where python 2^>nul') do (
        "%%P" -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3,11) else 1)" >nul 2>&1
        if not errorlevel 1 (
            set PYTHON_CMD="%%P"
            goto python_found
        )
    )
)

:python_found
if not defined PYTHON_CMD (
    echo.
    echo Python 3.11 was not found. Install Python 3.11 or add it to PATH.
    pause
    exit /b 1
)

echo Using Python 3.11.

%PYTHON_CMD% -c "import streamlit, pandas, numpy, dotenv, psycopg, langgraph, langchain_core, langchain_google_genai" >nul 2>&1
if errorlevel 1 (
    echo Installing project dependencies...
    %PYTHON_CMD% -m pip install -r requirements.txt
    if errorlevel 1 goto dependency_error
)

REM Validate the saved .env credentials; prompt only if they are absent or invalid.
%PYTHON_CMD% scripts\configure_database.py
if errorlevel 1 goto database_error

echo.
echo Launching Streamlit in your browser...
%PYTHON_CMD% -m streamlit run app.py
if errorlevel 1 goto app_error
exit /b 0

:dependency_error
echo.
echo Could not install the required Python packages.
echo Check your internet connection, then run this file again.
pause
exit /b 1

:database_error
echo.
echo Database credentials were not verified. Correct your PostgreSQL password and run this file again.
pause
exit /b 1

:app_error
echo.
echo Streamlit stopped with an error. Read the message above for details.
pause
exit /b 1
