@echo off
rem Start Kairo on the desktop: the round button on the right edge, and the chat/activity panel.
rem Type ".\dashboard" in the kairo folder. It also starts with Windows (Startup folder shortcut).
start "" /D "%~dp0." "%~dp0.venv\Scripts\pythonw.exe" -m interfaces.desktop_app
