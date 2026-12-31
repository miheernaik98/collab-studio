@echo off
cd /d "%~dp0"
if "%~1"=="" (
    if exist "dist\desktop\CollabStudio\CollabStudio.exe" (
        start "" "dist\desktop\CollabStudio\CollabStudio.exe"
        exit /b 0
    )
    if exist "dist\CollabStudio\CollabStudio.exe" (
        start "" "dist\CollabStudio\CollabStudio.exe"
        exit /b 0
    )
)
if not exist ".venv\Scripts\python.exe" (
    echo Virtual environment not found at .venv\Scripts\python.exe
    pause
    exit /b 1
)
".venv\Scripts\python.exe" main.py %*
