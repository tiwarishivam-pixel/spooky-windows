@echo off
rem Starts Spooky from this folder using the project's virtual environment.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m spooky
