#
# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     CMake toolchain file for amd64 clang-cl builds on Linux and Windows hosts
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#

get_filename_component(_NOBLEOS_REPO_ROOT "${CMAKE_CURRENT_LIST_DIR}/../.." ABSOLUTE)

if(CMAKE_HOST_WIN32)
    set(_NOBLEOS_LLVM_DIST "clang+llvm-23.1.7-x86_64-pc-windows-msvc")
    set(_NOBLEOS_LLVM_CACHE_HOME "$ENV{LOCALAPPDATA}/nobleos/llvm")
else()
    set(_NOBLEOS_LLVM_DIST "LLVM-23.1.7-Linux-X64")
    set(_NOBLEOS_LLVM_CACHE_HOME "$ENV{HOME}/.cache/nobleos/llvm")
endif()
if(DEFINED ENV{NOBLEOS_LLVM_CACHE} AND NOT "$ENV{NOBLEOS_LLVM_CACHE}" STREQUAL "")
    set(_NOBLEOS_LLVM_CACHE_HOME "$ENV{NOBLEOS_LLVM_CACHE}")
endif()
file(TO_CMAKE_PATH "${_NOBLEOS_LLVM_CACHE_HOME}/${_NOBLEOS_LLVM_DIST}" _NOBLEOS_DEFAULT_LLVM_ROOT)

set(NOBLEOS_LLVM_ROOT "${_NOBLEOS_DEFAULT_LLVM_ROOT}" CACHE PATH
    "Root directory of the pinned LLVM toolchain")

# Pass variables necessary for the toolchain (needed for try_compile)
set(CMAKE_TRY_COMPILE_PLATFORM_VARIABLES ARCH NOBLEOS_LLVM_ROOT USE_CLANG_CL)

set(CMAKE_SYSTEM_NAME Windows)
set(CMAKE_SYSTEM_PROCESSOR AMD64)

if(NOT DEFINED ARCH)
    set(ARCH "amd64")
endif()

set(USE_CLANG_CL ON CACHE BOOL "Use clang-cl compiler")

set(_NOBLEOS_LLVM_BIN "${NOBLEOS_LLVM_ROOT}/bin")

find_program(CMAKE_C_COMPILER NAMES clang-cl PATHS "${_NOBLEOS_LLVM_BIN}" NO_DEFAULT_PATH)
find_program(CMAKE_CXX_COMPILER NAMES clang-cl PATHS "${_NOBLEOS_LLVM_BIN}" NO_DEFAULT_PATH)
find_program(CMAKE_LINKER NAMES lld-link PATHS "${_NOBLEOS_LLVM_BIN}" NO_DEFAULT_PATH)
find_program(CMAKE_AR NAMES llvm-lib PATHS "${_NOBLEOS_LLVM_BIN}" NO_DEFAULT_PATH)
find_program(CMAKE_RC_COMPILER NAMES llvm-rc PATHS "${_NOBLEOS_LLVM_BIN}" NO_DEFAULT_PATH)
find_program(CMAKE_MT NAMES llvm-mt PATHS "${_NOBLEOS_LLVM_BIN}" NO_DEFAULT_PATH)
find_program(CMAKE_ASM_COMPILER NAMES clang PATHS "${_NOBLEOS_LLVM_BIN}" NO_DEFAULT_PATH)

if(NOT CMAKE_C_COMPILER OR NOT CMAKE_LINKER OR NOT CMAKE_AR OR NOT CMAKE_RC_COMPILER OR NOT CMAKE_MT OR NOT CMAKE_ASM_COMPILER)
    message(FATAL_ERROR
        "Pinned LLVM tools not found under NOBLEOS_LLVM_ROOT (${NOBLEOS_LLVM_ROOT}). "
        "Run tools/toolchain/fetch-llvm.sh or set NOBLEOS_LLVM_ROOT.")
endif()

# Temporary: 16-bit boot code needs GNU as because LLVM's .code16 Intel-syntax
# assembler misencodes call/ret/retf; goes away with BIOS boot in Phase 3.
# On Windows hosts mingw-w64 may be absent, so defer failure to boot-sector build time.
find_program(NOBLEOS_ASM16_GNU_AS NAMES x86_64-w64-mingw32-as i686-w64-mingw32-as)
if(NOT NOBLEOS_ASM16_GNU_AS AND NOT CMAKE_HOST_WIN32)
    message(FATAL_ERROR
        "No mingw-w64 GNU assembler found in PATH: need x86_64-w64-mingw32-as "
        "or i686-w64-mingw32-as (binutils-mingw-w64) for 16-bit boot code.")
endif()

# The Windows SDK's mc.exe takes the same -u -b -h -r options as binutils windmc.
if(CMAKE_HOST_WIN32)
    find_program(CMAKE_MC_COMPILER NAMES mc windmc)
else()
    find_program(CMAKE_MC_COMPILER NAMES x86_64-w64-mingw32-windmc windmc)
endif()
if(NOT CMAKE_MC_COMPILER)
    message(FATAL_ERROR
        "No message compiler found in PATH: need mc (Windows SDK) on Windows hosts, "
        "or x86_64-w64-mingw32-windmc / windmc elsewhere.")
endif()

set(CMAKE_C_COMPILER_AR "${CMAKE_AR}")
set(CMAKE_CXX_COMPILER_AR "${CMAKE_AR}")
set(CMAKE_ASM_COMPILER_AR "${CMAKE_AR}")
set(CMAKE_ASM_COMPILER_ID "Clang")

set(CMAKE_C_COMPILER_TARGET "x86_64-pc-windows-msvc")
set(CMAKE_CXX_COMPILER_TARGET "x86_64-pc-windows-msvc")
set(CMAKE_ASM_COMPILER_TARGET "x86_64-pc-windows-msvc")

# Allow CMake compiler checks to succeed without Windows SDK/CRT import libraries
set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)

# Avoid wrapping RC compiler with cmcldeps utility for clang-cl
set(CMAKE_NINJA_CMCLDEPS_RC OFF)

set(CMAKE_C_STANDARD_LIBRARIES "" CACHE INTERNAL "")

set(CMAKE_USER_MAKE_RULES_OVERRIDE "${_NOBLEOS_REPO_ROOT}/overrides-msvc.cmake")
