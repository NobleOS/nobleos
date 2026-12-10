
include(ExternalProject)

# Imported native-* targets that point at the host-tool executables.  A
# source build also makes each target depend on the ExternalProject; a
# prebuilt package is unpacked at configure time, so there is nothing to
# depend on.
function(setup_native_host_tools_targets)
    foreach(_tool ${HOST_TOOLS})
        add_executable(native-${_tool} IMPORTED)
        set_target_properties(native-${_tool} PROPERTIES IMPORTED_LOCATION ${HOST_TOOLS_BIN_DIR}/${HOST_EXTRA_DIR}${_tool}${HOST_EXE_SUFFIX})
        if(HOST_TOOLS_FROM_SOURCE)
            add_dependencies(native-${_tool} host-tools ${HOST_TOOLS_BIN_DIR}/${HOST_EXTRA_DIR}${_tool}${HOST_EXE_SUFFIX})
        endif()
    endforeach()

    foreach(_module ${HOST_MODULES})
        add_library(native-${_module} MODULE IMPORTED)
        set_target_properties(native-${_module} PROPERTIES IMPORTED_LOCATION ${HOST_TOOLS_BIN_DIR}/${HOST_EXTRA_DIR}${_module}${HOST_MODULE_SUFFIX})
        if(HOST_TOOLS_FROM_SOURCE)
            add_dependencies(native-${_module} host-tools ${HOST_TOOLS_BIN_DIR}/${HOST_EXTRA_DIR}${_module}${HOST_MODULE_SUFFIX})
        endif()
    endforeach()
endfunction()

# Unpack the package for HOST_TOOLS_KEY into HOST_TOOLS_BIN_DIR.  On failure,
# print one line saying why and leave out_ok FALSE so the caller builds from
# source.
function(download_prebuilt_host_tools out_ok)
    if(CMAKE_HOST_WIN32)
        set(_extension zip)
    else()
        set(_extension tar.zst)
    endif()
    set(_name "nobleos-host-tools-${HOST_TOOLS_PLATFORM}-${HOST_TOOLS_KEY}.${_extension}")
    set(_url "${NOBLEOS_HOST_TOOLS_URL}/${_name}")
    set(_archive "${REACTOS_BINARY_DIR}/host-tools/${_name}")
    set(_stamp "${REACTOS_BINARY_DIR}/host-tools/.prebuilt-${HOST_TOOLS_KEY}")

    if(EXISTS "${_stamp}")
        set(${out_ok} TRUE PARENT_SCOPE)
        return()
    endif()

    file(DOWNLOAD "${_url}" "${_archive}" STATUS _status LOG _log TLS_VERIFY ON)
    list(GET _status 0 _code)
    list(GET _status 1 _reason)
    if(NOT _code EQUAL 0)
        string(FIND "${_log}" "404" _not_found)
        if(NOT _not_found EQUAL -1)
            message(STATUS "Host tools: no prebuilt package for key ${HOST_TOOLS_KEY} (HTTP 404 at ${_url}); building from source")
        else()
            message(STATUS "Host tools: downloading ${_url} failed (${_reason}); building from source")
        endif()
        file(REMOVE "${_archive}")
        set(${out_ok} FALSE PARENT_SCOPE)
        return()
    endif()

    file(DOWNLOAD "${_url}.sha256" "${_archive}.sha256" STATUS _status LOG _log TLS_VERIFY ON)
    list(GET _status 0 _code)
    list(GET _status 1 _reason)
    if(NOT _code EQUAL 0)
        message(STATUS "Host tools: no .sha256 file for ${_name} (${_reason}); building from source")
        file(REMOVE "${_archive}")
        set(${out_ok} FALSE PARENT_SCOPE)
        return()
    endif()

    file(READ "${_archive}.sha256" _expected_text)
    string(REGEX MATCH "^[0-9a-fA-F]+" _expected "${_expected_text}")
    file(SHA256 "${_archive}" _actual)
    string(TOLOWER "${_expected}" _expected)
    if(NOT _expected STREQUAL _actual)
        message(STATUS "Host tools: SHA-256 mismatch for ${_name}; building from source")
        file(REMOVE "${_archive}" "${_archive}.sha256")
        set(${out_ok} FALSE PARENT_SCOPE)
        return()
    endif()

    file(MAKE_DIRECTORY "${HOST_TOOLS_BIN_DIR}")
    file(ARCHIVE_EXTRACT INPUT "${_archive}" DESTINATION "${HOST_TOOLS_BIN_DIR}")

    file(REMOVE "${_archive}" "${_archive}.sha256")
    file(WRITE "${_stamp}" "${_actual}\n")
    set(${out_ok} TRUE PARENT_SCOPE)
endfunction()

function(setup_host_tools)
    list(APPEND HOST_TOOLS asmpp bin2c widl gendib cabman fatten hpp isohybrid mkhive mkisofs obj2bin spec2def geninc mkshelllink txt2nls utf16le xml2sdb)
    if(NOT MSVC)
        list(APPEND HOST_TOOLS pefixup)
    endif()
    if ((ARCH STREQUAL "amd64") AND (CMAKE_C_COMPILER_ID STREQUAL "GNU"))
        execute_process(
            COMMAND ${CMAKE_C_COMPILER} --print-file-name=plugin
            OUTPUT_VARIABLE GCC_PLUGIN_DIR)
        string(STRIP ${GCC_PLUGIN_DIR} GCC_PLUGIN_DIR)
        list(APPEND CMAKE_HOST_TOOLS_EXTRA_ARGS -DGCC_PLUGIN_DIR=${GCC_PLUGIN_DIR})
        list(APPEND HOST_MODULES gcc_plugin_seh)
        if (CMAKE_HOST_WIN32)
            list(APPEND HOST_MODULES g++_plugin_seh)
        endif()
    endif()
    list(TRANSFORM HOST_TOOLS PREPEND "${REACTOS_BINARY_DIR}/host-tools/bin/" OUTPUT_VARIABLE HOST_TOOLS_OUTPUT)
    if (CMAKE_HOST_WIN32)
        list(TRANSFORM HOST_TOOLS_OUTPUT APPEND ".exe")
        set(HOST_EXE_SUFFIX ".exe")
        set(HOST_MODULE_SUFFIX ".dll")
    else()
        set(HOST_MODULE_SUFFIX ".so")
    endif()

    set(HOST_TOOLS_BIN_DIR "${REACTOS_BINARY_DIR}/host-tools/bin")
    set(HOST_TOOLS_ARCHIVE_DIR "${REACTOS_BINARY_DIR}/host-tools")

    # Normalize to the same format as our own ARCH, and add one for the VC shell
    string(TOLOWER "${CMAKE_HOST_SYSTEM_PROCESSOR}" lowercase_CMAKE_HOST_SYSTEM_PROCESSOR)
    if(lowercase_CMAKE_HOST_SYSTEM_PROCESSOR STREQUAL x86 OR lowercase_CMAKE_HOST_SYSTEM_PROCESSOR MATCHES "^i[3456]86$")
        set(HOST_ARCH i386)
        set(VCVARSALL_ARCH x86)
    elseif(lowercase_CMAKE_HOST_SYSTEM_PROCESSOR STREQUAL x86_64 OR lowercase_CMAKE_HOST_SYSTEM_PROCESSOR STREQUAL amd64)
        set(HOST_ARCH amd64)
        set(VCVARSALL_ARCH amd64_x86) # x64 host-tools are not happy compiling for x86...
    elseif(lowercase_CMAKE_HOST_SYSTEM_PROCESSOR STREQUAL arm)
        set(HOST_ARCH arm)
        set(VCVARSALL_ARCH arm)
    # 'aarch64' is used in GNU tools instead of 'arm64'
    elseif(lowercase_CMAKE_HOST_SYSTEM_PROCESSOR STREQUAL arm64 OR lowercase_CMAKE_HOST_SYSTEM_PROCESSOR STREQUAL aarch64)
        set(HOST_ARCH arm64)
        set(VCVARSALL_ARCH arm64)
    else()
        message(FATAL_ERROR "Unknown host architecture: ${lowercase_CMAKE_HOST_SYSTEM_PROCESSOR}")
    endif()

    # Key and package location.  The key is over the host-tool inputs and the
    # compiler identity, so a tree that does not touch the tools downloads the
    # package built from another revision.
    include(sdk/cmake/host-tools-inputs.cmake)
    nobleos_host_tools_platform(HOST_TOOLS_PLATFORM)
    nobleos_host_tools_key(HOST_TOOLS_KEY)
    set(NOBLEOS_HOST_TOOLS "prebuilt" CACHE STRING
        "How to obtain the host tools: prebuilt (download the package for the key) or source")
    set_property(CACHE NOBLEOS_HOST_TOOLS PROPERTY STRINGS prebuilt source)
    if(NOT NOBLEOS_HOST_TOOLS STREQUAL "prebuilt" AND NOT NOBLEOS_HOST_TOOLS STREQUAL "source")
        message(FATAL_ERROR "NOBLEOS_HOST_TOOLS must be prebuilt or source, not '${NOBLEOS_HOST_TOOLS}'")
    endif()
    set(NOBLEOS_HOST_TOOLS_URL "https://github.com/NobleOS/nobleos/releases/download/host-tools" CACHE STRING
        "Base URL of the prebuilt host-tool release assets")
    file(MAKE_DIRECTORY "${HOST_TOOLS_ARCHIVE_DIR}")
    file(WRITE "${HOST_TOOLS_ARCHIVE_DIR}/host-tools-key.txt" "${HOST_TOOLS_KEY}\n")

    set(HOST_TOOLS_KEY "${HOST_TOOLS_KEY}" CACHE INTERNAL "Key of the host-tool package")
    set(HOST_TOOLS_PLATFORM "${HOST_TOOLS_PLATFORM}" CACHE INTERNAL "Platform of the host-tool package")

    set(_use_prebuilt FALSE)
    if(NOBLEOS_HOST_TOOLS STREQUAL "prebuilt" AND CMAKE_VERSION VERSION_LESS 3.18)
        # file(ARCHIVE_EXTRACT) arrived in CMake 3.18.
        message(STATUS "Host tools: CMake ${CMAKE_VERSION} cannot unpack the prebuilt packages; building from source")
    elseif(NOBLEOS_HOST_TOOLS STREQUAL "prebuilt")
        download_prebuilt_host_tools(_downloaded)
        if(_downloaded)
            set(_use_prebuilt TRUE)
        endif()
    endif()

    if(_use_prebuilt)
        message(STATUS "Host tools: key ${HOST_TOOLS_KEY}, using prebuilt package for ${HOST_TOOLS_PLATFORM}")
        file(WRITE "${HOST_TOOLS_ARCHIVE_DIR}/host-tools-mode.txt" "downloaded prebuilt package\n")
        set(HOST_TOOLS_FROM_SOURCE FALSE)
        setup_native_host_tools_targets()
        return()
    endif()

    message(STATUS "Host tools: key ${HOST_TOOLS_KEY}, building from source")
    file(WRITE "${HOST_TOOLS_ARCHIVE_DIR}/host-tools-mode.txt" "built from source\n")
    set(HOST_TOOLS_FROM_SOURCE TRUE)

    if(ARCH STREQUAL HOST_ARCH)
        set(HOST_TOOLS_CMAKE_COMMAND "${CMAKE_COMMAND}")
        message("Not cross-compiling, no special host-tools cmake command")
    elseif(MSVC AND CMAKE_HOST_WIN32)
        message("Compiling on ${HOST_ARCH} for ${ARCH} (MSVC)")
        set(HOST_TOOLS_CMAKE_COMMAND "${REACTOS_BINARY_DIR}/host-tools/cmake_shim.cmd")
        if(MSVC_VERSION EQUAL 1900)
            file(WRITE ${HOST_TOOLS_CMAKE_COMMAND}
                "set VSCMD_SKIP_SENDTELEMETRY=1\n"
                "@call \"$ENV{VCINSTALLDIR}\\vcvarsall.bat\" ${VCVARSALL_ARCH}\n"
                "\"${CMAKE_COMMAND}\" %*"
            )
        elseif(MSVC_VERSION GREATER_EQUAL 1910)
            # 2017 and 2019 use the same folder structure
            file(WRITE ${HOST_TOOLS_CMAKE_COMMAND}
                "@set VSCMD_ARG_no_logo=1\n"
                "@call \"$ENV{VCINSTALLDIR}\\Auxiliary\\Build\\vcvarsall.bat\" /clean_env\n"
                "@call \"$ENV{VCINSTALLDIR}\\Auxiliary\\Build\\vcvarsall.bat\" ${VCVARSALL_ARCH}\n"
                "\"${CMAKE_COMMAND}\" %*"
            )
        else()
            message(FATAL "Unable to figure out vcvarsall path")
        endif()
    else()
        set(HOST_TOOLS_CMAKE_COMMAND "${CMAKE_COMMAND}")
        message("Cross-compiling on non-msvc, no special host-tools cmake command")
    endif()

    # NobleOS builds only with clang. On Windows hosts the host tools use the same pinned
    # clang-cl and LLVM tools as the target build, not MSVC cl. Elsewhere they are built
    # with the native compiler.
    if (USE_CLANG_CL AND CMAKE_HOST_WIN32)
        list(APPEND CMAKE_HOST_TOOLS_EXTRA_ARGS
            -DCMAKE_C_COMPILER=${CMAKE_C_COMPILER}
            -DCMAKE_CXX_COMPILER=${CMAKE_CXX_COMPILER}
            -DCMAKE_LINKER=${CMAKE_LINKER}
            -DCMAKE_AR=${CMAKE_AR}
            -DCMAKE_RC_COMPILER=${CMAKE_RC_COMPILER}
            -DCMAKE_MT=${CMAKE_MT})
    endif()

    if(NOT DEFINED HOST_BUILD_TYPE)
        set(HOST_BUILD_TYPE Debug)
    endif()

    if(CMAKE_GENERATOR STREQUAL "Ninja Multi-Config")
        set(_HOST_TOOLS_CMAKE_GENERATOR CMAKE_GENERATOR Ninja)
    else()
        set(_HOST_TOOLS_CMAKE_GENERATOR)
    endif()

    ExternalProject_Add(host-tools
        SOURCE_DIR ${REACTOS_SOURCE_DIR}
        PREFIX ${REACTOS_BINARY_DIR}/host-tools
        BINARY_DIR ${HOST_TOOLS_BIN_DIR}
        ${_HOST_TOOLS_CMAKE_GENERATOR}
        CMAKE_COMMAND ${HOST_TOOLS_CMAKE_COMMAND}
        CMAKE_ARGS
            -UCMAKE_TOOLCHAIN_FILE
            -DARCH:STRING=${ARCH}
            -DNOBLEOS_BUILDING_HOST_TOOLS=TRUE
            # Host tools never include the kernel debugger; the native compiler
            # also takes the non-MSVC branch of config.cmake, whose Debug
            # default would otherwise stop the configure here.
            -DKDBG=FALSE
            -DCMAKE_INSTALL_PREFIX=${REACTOS_BINARY_DIR}/host-tools
            -DTOOLS_FOLDER=${HOST_TOOLS_BIN_DIR}
            -DTARGET_COMPILER_ID=${CMAKE_C_COMPILER_ID}
            -DTARGET_BUILD_TYPE=${CMAKE_BUILD_TYPE}
            -DCMAKE_BUILD_TYPE=${HOST_BUILD_TYPE}
            ${CMAKE_HOST_TOOLS_EXTRA_ARGS}
        BUILD_ALWAYS TRUE
        INSTALL_COMMAND ${CMAKE_COMMAND} -E true
        BUILD_BYPRODUCTS ${HOST_TOOLS_OUTPUT}
    )

    setup_native_host_tools_targets()
endfunction()
