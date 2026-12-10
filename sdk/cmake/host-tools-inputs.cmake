#
# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     List the inputs of the host-tool build and key them
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
# The prebuilt host-tool packages are identified by a key that is a SHA-256
# over every input of the host-tool build.  nobleos_host_tools_input_files()
# expands the globs below, and nobleos_host_tools_key() hashes the contents of
# the files together with the host platform and the compiler identity.  The
# key therefore depends on what the files contain, not on their timestamps or
# on where the tree is checked out.
#
# The contents are hashed as checked out.  On Windows with core.autocrlf=true
# the same files contain CRLF line endings, so their hashes (and the Windows
# key) differ from a Linux checkout of the same revision.  The platforms have
# separate packages, so this is harmless; a Windows checkout with a different
# autocrlf setting simply gets a key without a package and builds from source.
#
# The list is directory-level on purpose: it has be complete, or a changed
# header would silently reuse a stale package.  tools/check-host-tools-inputs.py
# verifies it against the files ninja reports after a build.
#
set(NOBLEOS_HOST_TOOLS_INPUT_GLOBS
    # The tools, their shared headers and their own CMake files.
    sdk/tools/*
    sdk/include/host/*

    # Headers the tools take from the target tree.
    sdk/include/psdk/guiddef.h
    sdk/include/psdk/ndrtypes.h
    sdk/include/reactos/appcompat/sdbtagid.h
    sdk/include/reactos/appcompat/sdbtypes.h
    sdk/include/reactos/libs/zlib/*
    sdk/include/wine/list.h

    # Libraries shared with the OS: mkhive uses cmlib, mkisofs and cabman use
    # zlib, mkhive takes bitmap.c from rtl, and setup shares inflib.
    sdk/lib/cmlib/*
    sdk/lib/inflib/*
    sdk/lib/3rdparty/zlib/*
    sdk/lib/rtl/bitmap.c
    sdk/lib/rtl/rtl.h

    # xml2sdb compiles the apphelp shim-database writer.
    dll/appcompat/apphelp/sdbpapi.h
    dll/appcompat/apphelp/sdbstringtable.c
    dll/appcompat/apphelp/sdbstringtable.h
    dll/appcompat/apphelp/sdbwrite.c
    dll/appcompat/apphelp/sdbwrite.h

    # The build files and the templates that generate the version headers.
    CMakeLists.txt
    overrides-msvc.cmake
    cmake/*.cmake
    cmake/toolchains/*.cmake
    sdk/cmake/*.cmake
    sdk/include/reactos/version.cmake
    sdk/include/reactos/version.h.cmake
    sdk/include/reactos/buildno.h.cmake

    # The LLVM pin is the compiler identity of a Linux build.
    tools/toolchain/fetch-llvm.sh
)

# CMAKE_HOST_WIN32 and CMAKE_HOST_SYSTEM_PROCESSOR are only defined after a
# project(); fill them in for the script-mode entry point.
if(CMAKE_HOST_SYSTEM_NAME STREQUAL "Windows")
    set(_NOBLEOS_HOST_OS win)
else()
    set(_NOBLEOS_HOST_OS linux)
endif()
set(_NOBLEOS_HOST_PROCESSOR "${CMAKE_HOST_SYSTEM_PROCESSOR}")
if(_NOBLEOS_HOST_PROCESSOR STREQUAL "")
    if(_NOBLEOS_HOST_OS STREQUAL "win")
        set(_NOBLEOS_HOST_PROCESSOR "$ENV{PROCESSOR_ARCHITECTURE}")
    else()
        execute_process(COMMAND uname -m
                        OUTPUT_VARIABLE _NOBLEOS_HOST_PROCESSOR
                        OUTPUT_STRIP_TRAILING_WHITESPACE)
    endif()
endif()

# Set out_var to linux-amd64 or win-amd64.  Hosts of any other architecture
# are rejected: there are no packages for them.
function(nobleos_host_tools_platform out_var)
    string(TOLOWER "${_NOBLEOS_HOST_PROCESSOR}" _processor)
    if(_processor STREQUAL "amd64" OR _processor STREQUAL "x86_64")
        set(_arch amd64)
    else()
        message(FATAL_ERROR
            "Prebuilt host tools are available for amd64 hosts only; "
            "this host reports ${_NOBLEOS_HOST_PROCESSOR}.")
    endif()
    set(${out_var} "${_NOBLEOS_HOST_OS}-${_arch}" PARENT_SCOPE)
endfunction()

# Set out_var to the identity of the compiler whose output the packages hold.
# On Linux that is the LLVM pin the toolchain image is built from; on Windows
# it is the pinned clang-cl's version line.
function(nobleos_host_tools_compiler_identity out_var)
    if(DEFINED NOBLEOS_HOST_TOOLS_COMPILER_IDENTITY
       AND NOT NOBLEOS_HOST_TOOLS_COMPILER_IDENTITY STREQUAL "")
        set(${out_var} "${NOBLEOS_HOST_TOOLS_COMPILER_IDENTITY}" PARENT_SCOPE)
        return()
    endif()

    if(_NOBLEOS_HOST_OS STREQUAL "win")
        set(_compiler "${CMAKE_C_COMPILER}")
        if(NOT _compiler)
            find_program(_compiler NAMES clang-cl)
        endif()
        if(NOT _compiler)
            message(FATAL_ERROR "clang-cl not found; it is needed to identify the host tools")
        endif()
        execute_process(
            COMMAND "${_compiler}" --version
            OUTPUT_VARIABLE _version
            RESULT_VARIABLE _result
            ERROR_QUIET)
        if(NOT _result EQUAL 0)
            message(FATAL_ERROR "Could not run ${_compiler} --version")
        endif()
        string(REGEX MATCH "^[^\r\n]*" _version "${_version}")
        set(${out_var} "clang-cl ${_version}" PARENT_SCOPE)
    else()
        file(STRINGS "${NOBLEOS_ROOT}/tools/toolchain/fetch-llvm.sh" _pin
             REGEX "^readonly LLVM_VERSION=")
        if(NOT _pin)
            message(FATAL_ERROR
                "${NOBLEOS_ROOT}/tools/toolchain/fetch-llvm.sh has no LLVM_VERSION pin")
        endif()
        string(REGEX REPLACE "^readonly LLVM_VERSION=\"([^\"]*)\".*$" "\\1" _version "${_pin}")
        set(${out_var} "LLVM ${_version}" PARENT_SCOPE)
    endif()
endfunction()

# Set out_var to the sorted, relative paths of every input file.
function(nobleos_host_tools_input_files out_var)
    set(_files)
    foreach(_glob IN LISTS NOBLEOS_HOST_TOOLS_INPUT_GLOBS)
        if(_glob MATCHES "[*?]")
            file(GLOB_RECURSE _matches LIST_DIRECTORIES false
                 RELATIVE "${NOBLEOS_ROOT}" "${NOBLEOS_ROOT}/${_glob}")
            list(APPEND _files ${_matches})
        elseif(EXISTS "${NOBLEOS_ROOT}/${_glob}")
            list(APPEND _files "${_glob}")
        endif()
    endforeach()
    list(REMOVE_DUPLICATES _files)
    list(SORT _files)
    set(${out_var} "${_files}" PARENT_SCOPE)
endfunction()

# Set out_var to the package key.  Its input is
#
#     platform <host-platform>
#     compiler <compiler identity>
#     <relative/path>:<sha256 of contents>
#     ...
#
# with the file lines sorted by path.  The SHA-256 of that text is the key.
function(nobleos_host_tools_key out_var)
    nobleos_host_tools_input_files(_files)
    nobleos_host_tools_platform(_platform)
    nobleos_host_tools_compiler_identity(_compiler)

    set(_text "")
    foreach(_file IN LISTS _files)
        file(SHA256 "${NOBLEOS_ROOT}/${_file}" _hash)
        string(APPEND _text "${_file}:${_hash}\n")
    endforeach()
    string(SHA256 _key "platform ${_platform}\ncompiler ${_compiler}\n${_text}")
    set(${out_var} "${_key}" PARENT_SCOPE)
endfunction()
