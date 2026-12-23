@echo off
rem The zazen command from a source folder. "zazen.cmd path on" makes it work in every terminal.
"%~dp0venv\Scripts\python.exe" "%~dp0zazen_cli.py" %*
