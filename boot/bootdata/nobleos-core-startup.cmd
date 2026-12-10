@echo off
rem PROJECT:     NobleOS
rem LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
rem PURPOSE:     Run the logon startup entries and the core shell test marker
rem COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
rem
rem cmd.exe runs this script through its AutoRun value when the shell starts,
rem after logon. Explorer is not running in the core profile, so this script
rem does what Explorer would do for the machine: run the RunOnce values and
rem then the Run values. The NOBLEOS_IN_AUTORUN marker stops the cmd processes
rem spawned by those entries from running them again in a loop.
rem
rem The core boot marker is enabled by test data only: the installed-system
rem test sets NOBLEOS_TEST_MARKER in the machine environment, the live-image
rem test puts a NOBLTEST file next to the system root or attaches a small CD
rem with that file at its root. A normal install has none of them.
rem
rem COM2 is the documented marker port. It is not present on every machine,
rem so also write to COM1, which every test VM has.

if defined NOBLEOS_TEST_MARKER goto emit
if exist "%SystemRoot%\NOBLTEST" goto emit
if exist D:\NOBLTEST goto emit
if exist E:\NOBLTEST goto emit
if exist F:\NOBLTEST goto emit
goto startup

:emit
echo NobleOS_core_shell_ready>COM2
echo NobleOS_core_shell_ready>COM1

:startup
if defined NOBLEOS_IN_AUTORUN goto :eof
set NOBLEOS_IN_AUTORUN=1

if exist "%SystemRoot%\system32\dbgprint.exe" "%SystemRoot%\system32\dbgprint.exe" CORE_AUTORUN_START

:: Machine RunOnce entries, consumed one by one and run synchronously.
for /f "tokens=1,2,*" %%a in ('reg query "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce" 2^>nul') do (
    if /i "%%b"=="REG_SZ" (
        if exist "%SystemRoot%\system32\dbgprint.exe" "%SystemRoot%\system32\dbgprint.exe" CORE_RUNONCE_ENTRY %%a
        reg delete "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce" /v "%%a" /f >nul 2>&1
        start /wait "" %%c
    )
)

:: Machine Run entries, started in the background.
for /f "tokens=1,2,*" %%a in ('reg query "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run" 2^>nul') do (
    if exist "%SystemRoot%\system32\dbgprint.exe" "%SystemRoot%\system32\dbgprint.exe" CORE_RUN_ENTRY %%a
    if /i "%%b"=="REG_SZ" start "" %%c
    if /i "%%b"=="REG_EXPAND_SZ" start "" %%c
)
