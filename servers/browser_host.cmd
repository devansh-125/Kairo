@echo off
rem Chrome starts this for the Kairo extension (Native Messaging, D-36). It runs Kairo's browser bridge
rem with Kairo's own Python. Chrome talks to it through stdin and stdout, so nothing else may print here.
"%~dp0..\.venv\Scripts\python.exe" "%~dp0browser_host.py" %*
