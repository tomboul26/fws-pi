@echo off
echo Copie du script en local...
copy "%~dp0copy-userdata.ps1" "%TEMP%\fws-copy.ps1" > nul
powershell -ExecutionPolicy Bypass -File "%TEMP%\fws-copy.ps1" -Template "%~dp0user-data-template.yaml"
del "%TEMP%\fws-copy.ps1" > nul
pause
