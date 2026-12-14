@echo off
rem Lets you type "proxai setup", "proxai gui" etc. from cmd or PowerShell without changing execution policy.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0proxai.ps1" %*
