option(NO_REACTOS_BUILDNO "If true, disables the generation of buildno.h and version.h for each configure" OFF)

set(KERNEL_VERSION_MAJOR "0")
set(KERNEL_VERSION_MINOR "4")
set(KERNEL_VERSION_PATCH_LEVEL "17")
set(COPYRIGHT_YEAR "2026")

# KERNEL_VERSION_BUILD_TYPE is "dev" for Git builds
# or "RC1", "RC2", "" for releases.
set(KERNEL_VERSION_BUILD_TYPE "dev")

set(KERNEL_VERSION "${KERNEL_VERSION_MAJOR}.${KERNEL_VERSION_MINOR}.${KERNEL_VERSION_PATCH_LEVEL}-${WINARCH}")
if(NOT KERNEL_VERSION_BUILD_TYPE STREQUAL "")
    set(KERNEL_VERSION "${KERNEL_VERSION}-${KERNEL_VERSION_BUILD_TYPE}")
endif()

math(EXPR REACTOS_DLL_VERSION_MAJOR "${KERNEL_VERSION_MAJOR}+42")
set(DLL_VERSION_STR "${REACTOS_DLL_VERSION_MAJOR}.${KERNEL_VERSION_MINOR}.${KERNEL_VERSION_PATCH_LEVEL}")
if(NOT KERNEL_VERSION_BUILD_TYPE STREQUAL "")
    set(DLL_VERSION_STR "${DLL_VERSION_STR}-${KERNEL_VERSION_BUILD_TYPE}")
endif()

# Get Git revision and commit timestamp
set(COMMIT_HASH "unknown-hash")
set(REVISION "unknown-revision")
set(NOBLEOS_SOURCE_DATE_EPOCH "")
if(DEFINED ENV{SOURCE_DATE_EPOCH} AND NOT "$ENV{SOURCE_DATE_EPOCH}" STREQUAL "")
    set(NOBLEOS_SOURCE_DATE_EPOCH "$ENV{SOURCE_DATE_EPOCH}")
endif()

if((EXISTS "${REACTOS_SOURCE_DIR}/.git") AND (NOT NO_REACTOS_BUILDNO))
    find_package(Git)
    if(GIT_FOUND)
        execute_process(
            COMMAND "${GIT_EXECUTABLE}" rev-parse HEAD
            WORKING_DIRECTORY ${REACTOS_SOURCE_DIR}
            OUTPUT_VARIABLE GIT_COMMIT_HASH
            RESULT_VARIABLE GIT_CALL_RESULT
            OUTPUT_STRIP_TRAILING_WHITESPACE
        )
        if(GIT_CALL_RESULT EQUAL 0)
            set(COMMIT_HASH "${GIT_COMMIT_HASH}")
        endif()

        execute_process(
            COMMAND "${GIT_EXECUTABLE}" describe --abbrev=7 --long --always
            WORKING_DIRECTORY ${REACTOS_SOURCE_DIR}
            OUTPUT_VARIABLE GIT_DESCRIBE_REVISION
            RESULT_VARIABLE GIT_CALL_RESULT
            OUTPUT_STRIP_TRAILING_WHITESPACE
        )
        if(GIT_CALL_RESULT EQUAL 0)
            set(REVISION "${GIT_DESCRIBE_REVISION}")
        endif()

        if(NOBLEOS_SOURCE_DATE_EPOCH STREQUAL "")
            execute_process(
                COMMAND "${GIT_EXECUTABLE}" log -1 --format=%ct
                WORKING_DIRECTORY ${REACTOS_SOURCE_DIR}
                OUTPUT_VARIABLE GIT_COMMIT_TIMESTAMP
                RESULT_VARIABLE GIT_CALL_RESULT
                OUTPUT_STRIP_TRAILING_WHITESPACE
            )
            if(GIT_CALL_RESULT EQUAL 0 AND GIT_COMMIT_TIMESTAMP MATCHES "^[0-9]+$")
                set(NOBLEOS_SOURCE_DATE_EPOCH "${GIT_COMMIT_TIMESTAMP}")
            endif()
        endif()
    endif()
endif()

if (NOT NO_REACTOS_BUILDNO)
    if(NOT NOBLEOS_SOURCE_DATE_EPOCH STREQUAL "" AND (NOT DEFINED ENV{SOURCE_DATE_EPOCH} OR "$ENV{SOURCE_DATE_EPOCH}" STREQUAL ""))
        set(ENV{SOURCE_DATE_EPOCH} "${NOBLEOS_SOURCE_DATE_EPOCH}")
        string(TIMESTAMP KERNEL_VERSION_BUILD %Y%m%d UTC)
        unset(ENV{SOURCE_DATE_EPOCH})
    else()
        string(TIMESTAMP KERNEL_VERSION_BUILD %Y%m%d UTC)
    endif()
else()
    set(KERNEL_VERSION_BUILD "custom")
endif()

configure_file(sdk/include/reactos/version.h.cmake ${REACTOS_BINARY_DIR}/sdk/include/reactos/version.h)
configure_file(sdk/include/reactos/buildno.h.cmake ${REACTOS_BINARY_DIR}/sdk/include/reactos/buildno.h)
