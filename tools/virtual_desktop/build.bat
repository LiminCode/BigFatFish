@echo off
rem Compile the vendored VirtualDesktop source with the .NET Framework compiler that ships with Windows.
rem BigFatFish compiles it by itself on first use (pet/desktop_layout_backend.py); this script is for troubleshooting.
setlocal
set "HERE=%~dp0"
set "CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%CSC%" set "CSC=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe"
if not exist "%CSC%" (
  echo csc.exe not found under %WINDIR%\Microsoft.NET
  exit /b 1
)
if not exist "%HERE%bin" mkdir "%HERE%bin"
"%CSC%" -nologo -optimize -target:exe "-out:%HERE%bin\VirtualDesktop.exe" "%HERE%VirtualDesktop11-24H2.cs"
if errorlevel 1 exit /b 1
echo Built %HERE%bin\VirtualDesktop.exe
"%HERE%bin\VirtualDesktop.exe" /List
