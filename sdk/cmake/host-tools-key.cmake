#
# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Print the host-tools package key from a source tree
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
# Standalone entry point for CI and tools/check-host-tools-inputs.py; the
# configure itself computes the same key through sdk/cmake/host-tools.cmake.
#
#   cmake -DNOBLEOS_ROOT=<source> -P sdk/cmake/host-tools-key.cmake
#
# prints the key.  With -DNOBLEOS_HOST_TOOLS_KEY_FILE=<file> it writes the key
# there instead, and with -DNOBLEOS_HOST_TOOLS_LIST_FILE=<file> it writes the
# covered input files, one per line.
#
if(NOT DEFINED NOBLEOS_ROOT OR NOBLEOS_ROOT STREQUAL "")
    get_filename_component(NOBLEOS_ROOT "${CMAKE_CURRENT_LIST_DIR}/../.." ABSOLUTE)
endif()
if(NOT EXISTS "${NOBLEOS_ROOT}/CMakeLists.txt")
    message(FATAL_ERROR "NOBLEOS_ROOT is not a NobleOS tree: ${NOBLEOS_ROOT}")
endif()

include("${CMAKE_CURRENT_LIST_DIR}/host-tools-inputs.cmake")

if(DEFINED NOBLEOS_HOST_TOOLS_LIST_FILE AND NOT NOBLEOS_HOST_TOOLS_LIST_FILE STREQUAL "")
    nobleos_host_tools_input_files(_files)
    string(REPLACE ";" "\n" _list "${_files}")
    file(WRITE "${NOBLEOS_HOST_TOOLS_LIST_FILE}" "${_list}\n")
endif()

nobleos_host_tools_key(_key)
if(DEFINED NOBLEOS_HOST_TOOLS_KEY_FILE AND NOT NOBLEOS_HOST_TOOLS_KEY_FILE STREQUAL "")
    file(WRITE "${NOBLEOS_HOST_TOOLS_KEY_FILE}" "${_key}\n")
elseif(NOT DEFINED NOBLEOS_HOST_TOOLS_LIST_FILE OR NOBLEOS_HOST_TOOLS_LIST_FILE STREQUAL "")
    # message() writes to stderr; callers capture the key from stdout.
    execute_process(COMMAND "${CMAKE_COMMAND}" -E echo "${_key}")
endif()
