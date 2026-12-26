@echo off
setlocal
set "VENV=%USERPROFILE%\.venvs\desktop-tutor"
set "PYTHONPATH=%~dp0src"
if exist "%VENV%\Scripts\pythonw.exe" goto run
echo Preparando o Desktop Tutor AI. Isso acontece so na primeira vez...
py -3 -m venv "%VENV%" || goto fail
"%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check -e "%~dp0." || goto fail
:run
start "" "%VENV%\Scripts\pythonw.exe" -m desktop_tutor
exit /b 0
:fail
rmdir /s /q "%VENV%" 2>nul
echo A preparacao falhou. Confira se o Python 3.12 ou mais novo esta instalado.
pause
exit /b 1
