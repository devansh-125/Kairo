@echo off
rem Start Kairo in the terminal. Type "kairo" in the kairo folder.
uv run --directory "%~dp0." python -m interfaces.terminal
