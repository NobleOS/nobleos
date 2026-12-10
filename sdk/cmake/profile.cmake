# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Build profile selection (core or desktop) and profile helpers
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
# NOBLEOS_PROFILE selects the system that is built:
#
#   core     headless system: no shell/desktop binaries, boots to cmd.exe
#   desktop  the complete graphical system
#
# Directories that build only desktop binaries are added with
# nobleos_desktop_subdirectory() so the split is one list and one function.

set(NOBLEOS_PROFILE "core" CACHE STRING "NobleOS build profile: core or desktop")
set_property(CACHE NOBLEOS_PROFILE PROPERTY STRINGS core desktop)

if(NOT NOBLEOS_PROFILE STREQUAL "core" AND NOT NOBLEOS_PROFILE STREQUAL "desktop")
    message(FATAL_ERROR
        "NOBLEOS_PROFILE must be 'core' or 'desktop', not '${NOBLEOS_PROFILE}'")
endif()

message(STATUS "NobleOS profile: ${NOBLEOS_PROFILE}")

# The static INFs of the core profile are filtered with a small Python script
# that handles the backslash continuations of multi-line registry values.
if(NOBLEOS_PROFILE STREQUAL "core")
    find_package(Python3 COMPONENTS Interpreter REQUIRED)
endif()

# Directories whose whole build is desktop-only. A directory that mixes core
# and desktop subdirectories stays in the parent list and wraps the desktop
# children instead.
set(NOBLEOS_DESKTOP_DIRS
    base/applications/control
    base/applications/drwtsn32
    base/applications/kbswitch
    base/applications/mmc
    base/applications/mmc_new
    base/applications/msconfig
    base/applications/mscutils
    base/applications/mstsc
    base/applications/network/ftp
    base/applications/network/telnet
    base/applications/network/wlanconf
    base/applications/regedt32
    base/applications/utilman
    base/applications/winver
    base/applications/wusa
    base/shell/explorer
    base/shell/filebrowser
    base/shell/rshell
    base/system/conime
    base/system/logonui
    base/ctf/ctfmon
    base/ctf/msutb
    dll/cpl
    dll/directx
    dll/opengl
    dll/shellext
    dll/win32/acledit
    dll/win32/aclui
    dll/win32/avicap32
    dll/win32/avifil32
    dll/win32/beepmidi
    dll/win32/bluetoothapis
    dll/win32/browseui
    dll/win32/bthci
    dll/win32/compstui
    dll/win32/cryptdlg
    dll/win32/cryptui
    dll/win32/dcomp
    dll/win32/devmgr
    dll/win32/dwmapi
    dll/win32/fontsub
    dll/win32/hhctrl.ocx
    dll/win32/hlink
    dll/win32/ieframe
    dll/win32/ieproxy
    dll/win32/iernonce
    dll/win32/inetcomm
    dll/win32/itircl
    dll/win32/itss
    dll/win32/l3codeca.acm
    dll/win32/mapi32
    dll/win32/mciavi32
    dll/win32/mcicda
    dll/win32/mciqtz32
    dll/win32/mciseq
    dll/win32/mciwave
    dll/win32/mmdrv
    dll/win32/modemui
    dll/win32/msacm32
    dll/win32/msacm32.drv
    dll/win32/msadp32.acm
    dll/win32/mscoree
    dll/win32/msftedit
    dll/win32/msg711.acm
    dll/win32/msgsm32.acm
    dll/win32/mshtml
    dll/win32/mshtml.tlb
    dll/win32/msimtf
    dll/win32/msisys.ocx
    dll/win32/msports
    dll/win32/msrle32
    dll/win32/msvfw32
    dll/win32/msvidc32
    dll/win32/mycomput
    dll/win32/netid
    dll/win32/objsel
    dll/win32/oledlg
    dll/win32/rasdlg
    dll/win32/riched20
    dll/win32/riched32
    dll/win32/serialui
    dll/win32/shdoclc
    dll/win32/shdocvw
    dll/win32/shimgvw
    dll/win32/sndblst
    dll/win32/sti
    dll/win32/storprop
    dll/win32/t2embed
    dll/win32/tapiui
    dll/win32/themeui
    dll/win32/twain_32
    dll/win32/uiautomationcore
    dll/win32/wdmaud.drv
    dll/win32/windowscodecsext
    dll/win32/wmvcore
    dll/win32/xinput1_1
    dll/win32/xinput1_2
    dll/win32/xinput1_3
    dll/win32/xinput9_1_0
    drivers/filesystems/btrfs
    drivers/filesystems/ext2
    drivers/filesystems/nfs
    drivers/filesystems/udfs
    drivers/multimedia
    win32ss/printing/base/ntprint
    win32ss/printing/base/printui
    win32ss/printing/base/spoolss
    win32ss/printing/base/spoolsv
    win32ss/printing/monitors
    win32ss/printing/processors
    win32ss/printing/providers
    subsystems/mvdm
)

# uxtheme is listed as desktop in the strip inventory, but core shell32,
# comctl32, msctfime and the comctl32 tests link against it. The headless
# system keeps the theme API DLL so those targets stay buildable; the theme
# service, theme UI and theme content remain desktop.
#
# advpack is listed as desktop, but core urlmon loads it from DllInstall to
# register its proxy: with the DLL absent the registration crashed setup. It
# is a 3k-line library with core-only imports.
#
# cicero is listed as desktop, but the core text services (msctf, msctfime)
# link the static cicero library, so it stays in core.
#
# shsvcs is the Themes service DLL. The Themes service is part of the core
# netsvcs svchost group; with the DLL absent svchost failed while starting the
# group. The 326-line service is kept in core and simply idles there.

# Add a directory only in the desktop profile.
function(nobleos_desktop_subdirectory _dir)
    if(NOBLEOS_PROFILE STREQUAL "desktop")
        add_subdirectory(${_dir})
    endif()
endfunction()

# Names of the binaries built by desktop directories. They are used to drop
# static INF entries (hive, setup, shortcut and txtsetup entries) that name a
# desktop-only binary when the core profile is built. The list is derived from
# the directories above so it cannot drift from the build.
set(NOBLEOS_DESKTOP_BINARIES "")
if(NOBLEOS_PROFILE STREQUAL "core")
    foreach(_dir IN LISTS NOBLEOS_DESKTOP_DIRS)
        file(GLOB_RECURSE _profile_cms
            "${NOBLEOS_ROOT}/${_dir}/CMakeLists.txt")
        foreach(_profile_cm IN LISTS _profile_cms)
            file(READ "${_profile_cm}" _profile_text)
            string(REGEX MATCHALL
                "add_(executable|library|module)[ \t\r\n]*\\([ \t\r\n]*[A-Za-z0-9_.+-]+"
                _profile_matches "${_profile_text}")
            foreach(_profile_match IN LISTS _profile_matches)
                string(REGEX REPLACE
                    "^add_(executable|library|module)[ \t\r\n]*\\([ \t\r\n]*"
                    "" _profile_name "${_profile_match}")
                string(TOLOWER "${_profile_name}" _profile_name)
                list(APPEND NOBLEOS_DESKTOP_BINARIES "${_profile_name}")
                # Targets such as l3codeca.acm or mshtml.tlb carry their
                # output extension in the target name; also match the base.
                string(REGEX REPLACE
                    "\\.(tlb|acm|drv|ime|cpl|ocx|exe|dll)$" ""
                    _profile_base "${_profile_name}")
                if(NOT _profile_base STREQUAL _profile_name)
                    list(APPEND NOBLEOS_DESKTOP_BINARIES "${_profile_base}")
                endif()
            endforeach()
        endforeach()
    endforeach()
    list(REMOVE_DUPLICATES NOBLEOS_DESKTOP_BINARIES)
    list(SORT NOBLEOS_DESKTOP_BINARIES)
endif()

# Bare names that appear in hive values without a file extension. They are
# dropped from core hives as whole lines.
set(NOBLEOS_DESKTOP_EXTRA_NAMES nfs41_driver)
# INF files that install a desktop driver (the file name does not match the
# driver target name).
set(NOBLEOS_DESKTOP_INFS bda.inf)

set(NOBLEOS_DESKTOP_NAMES_FILE
    "${CMAKE_BINARY_DIR}/nobleos-desktop-binaries.txt")
file(WRITE "${NOBLEOS_DESKTOP_NAMES_FILE}"
    "# Binary names built by desktop-only directories.\n")
foreach(_profile_name IN LISTS NOBLEOS_DESKTOP_BINARIES)
    file(APPEND "${NOBLEOS_DESKTOP_NAMES_FILE}" "${_profile_name}\n")
endforeach()
foreach(_profile_name IN LISTS NOBLEOS_DESKTOP_EXTRA_NAMES NOBLEOS_DESKTOP_INFS)
    file(APPEND "${NOBLEOS_DESKTOP_NAMES_FILE}" "${_profile_name}\n")
endforeach()

set(NOBLEOS_EXTRA_NAMES_FILE
    "${CMAKE_BINARY_DIR}/nobleos-desktop-extra-names.txt")
file(WRITE "${NOBLEOS_EXTRA_NAMES_FILE}" "")
foreach(_profile_name IN LISTS NOBLEOS_DESKTOP_EXTRA_NAMES NOBLEOS_DESKTOP_INFS)
    file(APPEND "${NOBLEOS_EXTRA_NAMES_FILE}" "${_profile_name}\n")
endforeach()

# Generate a profile-filtered copy of a static INF. In the desktop profile
# the source is used unchanged. In core the output has every whole line that
# names a desktop-only binary removed.
#
#   nobleos_profile_inf(<input> <output> <target> <output_var>)
#
# <OUTPUT_VAR> is the path to pass to the build (source in desktop, generated
# file in core). <target> is a custom target that produces the generated file.
function(nobleos_profile_inf _input _output _target _outvar)
    if(NOBLEOS_PROFILE STREQUAL "desktop")
        # Callers may always pass the target to add_cd_file; keep it defined.
        if(NOT TARGET ${_target})
            add_custom_target(${_target})
        endif()
        set(${_outvar} "${_input}" PARENT_SCOPE)
        return()
    endif()

    add_custom_command(
        OUTPUT "${_output}"
        COMMAND ${Python3_EXECUTABLE}
            "${NOBLEOS_ROOT}/sdk/cmake/profile_inf.py"
            "${_input}" "${_output}"
            "${NOBLEOS_DESKTOP_NAMES_FILE}" "${NOBLEOS_EXTRA_NAMES_FILE}"
        DEPENDS "${_input}" "${NOBLEOS_DESKTOP_NAMES_FILE}"
                "${NOBLEOS_EXTRA_NAMES_FILE}"
                "${NOBLEOS_ROOT}/sdk/cmake/profile_inf.py"
        COMMENT "Removing desktop-only entries from ${_input}")
    add_custom_target(${_target} DEPENDS "${_output}")
    set(${_outvar} "${_output}" PARENT_SCOPE)
endfunction()

# Create an import library for a desktop DLL that a core module delay-loads.
# Only the import library is built; the DLL itself stays desktop-only.
function(nobleos_desktop_importlib _name _spec)
    if(NOT NOBLEOS_PROFILE STREQUAL "core")
        return()
    endif()
    if(NOT TARGET lib${_name})
        generate_import_lib(lib${_name} ${_name}.dll ${_spec}
            "--version=${DLL_EXPORT_VERSION}"
            "$<${DBG_CONFIG_EXPR}:--dbg>")
    endif()
endfunction()

# Write the registry entries that differ between the profiles as a small INF
# and append it after the common hives. Later imports overwrite earlier
# values, so this wins over hivesft.inf without touching the shared file.
function(nobleos_add_profile_registry_inf)
    set(_header [=[
[Version]
Signature = "$Windows NT$"

[AddReg]
]=])

    set(_inf "${CMAKE_BINARY_DIR}/boot/bootdata/nobleos_profile.inf")
    if(NOBLEOS_PROFILE STREQUAL "core")
        set(_shell "%SystemRoot%\\system32\\cmd.exe")
    else()
        set(_shell "%SystemRoot%\\explorer.exe")
    endif()
    # Later registry imports overwrite earlier values, so this entry wins over
    # the explorer.exe shell in hivesft.inf.
    file(WRITE "${_inf}" "${_header}"
        "HKLM,\"SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Winlogon\",\"Shell\",0x00020000,\"${_shell}\"\n")

    if(NOBLEOS_PROFILE STREQUAL "core")
        # Explorer is not running in core, so nothing would process the
        # machine RunOnce key. cmd.exe runs this hook when the shell starts.
        file(APPEND "${_inf}"
            "; Run the machine RunOnce entries at shell startup\n"
            "HKLM,\"SOFTWARE\\Microsoft\\Command Processor\",\"AutoRun\",0x00020000,\"%SystemRoot%\\system32\\nobleos-core-startup.cmd\"\n")
    endif()

    set_property(GLOBAL APPEND PROPERTY REGISTRY_INF_LIST "${_inf}")
endfunction()
