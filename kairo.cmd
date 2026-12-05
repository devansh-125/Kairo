@echo off
rem Start Kairo in the terminal. Type "kairo" in the kairo folder ("kairo --own-loop": Kairo's own loop, D-57).
uv run --directory "%~dp0." python -m interfaces.terminal %*
