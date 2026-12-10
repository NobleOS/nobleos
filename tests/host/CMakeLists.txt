#
# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Configure, build and run every test that runs on the build host
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
# A standalone project, configured with the host compiler rather than the
# clang-cl cross toolchain.  The host tools and host libraries are not
# re-listed here: adding the tree with NOBLEOS_BUILDING_HOST_TOOLS builds
# them through sdk/tools/CMakeLists.txt and sdk/lib/CMakeLists.txt, exactly
# as sdk/cmake/host-tools.cmake does for the main build.
#
#   cmake -S tests/host -B out/host-tests -G Ninja
#   cmake --build out/host-tests
#   ctest --test-dir out/host-tests --output-on-failure
#
cmake_minimum_required(VERSION 3.17)
project(nobleos_host_tests LANGUAGES C CXX)

set(NOBLEOS_SOURCE_DIR "${CMAKE_CURRENT_LIST_DIR}/../..")

option(NOBLEOS_HOST_SANITIZE
       "Build the host libraries, tools and tests with AddressSanitizer and UndefinedBehaviorSanitizer"
       OFF)
option(NOBLEOS_HOST_FUZZ
       "Build the libFuzzer targets and run each briefly under CTest (requires Clang)"
       OFF)

if(NOBLEOS_HOST_FUZZ AND NOT CMAKE_C_COMPILER_ID STREQUAL "Clang")
    message(FATAL_ERROR
        "NOBLEOS_HOST_FUZZ=ON needs Clang: pass -DCMAKE_C_COMPILER=clang "
        "-DCMAKE_CXX_COMPILER=clang++ (the sanitizer and fuzzer runtimes are LLVM's).")
endif()

if(NOBLEOS_HOST_SANITIZE)
    add_compile_options(-fsanitize=address,undefined -fno-sanitize-recover=undefined
                        -fno-omit-frame-pointer)
    add_link_options(-fsanitize=address,undefined)
endif()

if(NOBLEOS_HOST_FUZZ)
    # The hive and INF readers assert on malformed input.  A fuzzer should
    # treat that as a rejected input, not as a crash, so build without asserts.
    add_compile_definitions(NDEBUG)
endif()

enable_testing()

# The test executables include the host-library headers directly, which take
# ARCH from TARGET_<arch> when PAGE_SIZE is not otherwise defined.
add_compile_definitions(TARGET_amd64)

# Build the host tools and host libraries from the tree.
set(NOBLEOS_BUILDING_HOST_TOOLS TRUE)
add_subdirectory("${NOBLEOS_SOURCE_DIR}" "${CMAKE_CURRENT_BINARY_DIR}/nobleos")

find_package(Python3 REQUIRED COMPONENTS Interpreter)

# Each Python test module is its own CTest entry.
file(GLOB NOBLEOS_PYTHON_TESTS CONFIGURE_DEPENDS
     "${NOBLEOS_SOURCE_DIR}/tools/tests/test_*.py")
foreach(_test IN LISTS NOBLEOS_PYTHON_TESTS)
    get_filename_component(_module "${_test}" NAME_WE)
    add_test(NAME "python.${_module}"
             COMMAND "${Python3_EXECUTABLE}" -m unittest -v "${_module}")
    set_tests_properties("python.${_module}" PROPERTIES
        WORKING_DIRECTORY "${NOBLEOS_SOURCE_DIR}/tools/tests"
        ENVIRONMENT "PYTHONDONTWRITEBYTECODE=1")
endforeach()

# The golden-output test for the spec file parser.
add_test(NAME spec2def.golden
         COMMAND "${Python3_EXECUTABLE}"
                 "${NOBLEOS_SOURCE_DIR}/sdk/tools/spec2def/tests/test.py"
                 $<TARGET_FILE:spec2def>)

# The source-tree check for non-UTF-8 resource files.
add_test(NAME tools.check-rc-utf8
         COMMAND "${Python3_EXECUTABLE}"
                 "${NOBLEOS_SOURCE_DIR}/tools/check-rc-utf8.py")
set_tests_properties(tools.check-rc-utf8 PROPERTIES
    WORKING_DIRECTORY "${NOBLEOS_SOURCE_DIR}")

# Source-tree lint checks that need no compiler.  Each entry is a separate
# test so a failure names the rule it broke.
foreach(_lint x86 reactos headers)
    add_test(NAME "lint.${_lint}"
             COMMAND "${Python3_EXECUTABLE}"
                     "${CMAKE_CURRENT_SOURCE_DIR}/lint/check_lint.py" "${_lint}")
    set_tests_properties("lint.${_lint}" PROPERTIES
        WORKING_DIRECTORY "${NOBLEOS_SOURCE_DIR}")
endforeach()

# ---------------------------------------------------------------------------
# C unit tests for the host libraries the OS also uses.
# ---------------------------------------------------------------------------

# cmlib: create a hive in memory, write it out, and load it back.
add_executable(cmlib_hive_test
    cmlib/hive_test.c
    cmlib/host_support.c
    "${NOBLEOS_SOURCE_DIR}/sdk/tools/mkhive/rtl.c")
target_include_directories(cmlib_hive_test PRIVATE
    "${NOBLEOS_SOURCE_DIR}/sdk/tools/mkhive"
    "${NOBLEOS_SOURCE_DIR}/sdk/lib/rtl"
    "${NOBLEOS_SOURCE_DIR}/sdk/lib/inflib")
target_compile_definitions(cmlib_hive_test PRIVATE CMLIB_HOST MKHIVE_HOST)
if(NOT MSVC)
    target_compile_options(cmlib_hive_test PRIVATE -fshort-wchar)
endif()
target_link_libraries(cmlib_hive_test PRIVATE cmlibhost unicode host_includes)

add_test(NAME cmlib.hive COMMAND cmlib_hive_test)

# inflib: parse a buffered INF file.
add_executable(inflib_inf_test inflib/inf_test.c)
target_compile_definitions(inflib_inf_test PRIVATE INFLIB_HOST)
if(NOT MSVC)
    target_compile_options(inflib_inf_test PRIVATE -fshort-wchar)
endif()
target_link_libraries(inflib_inf_test PRIVATE inflibhost unicode host_includes)

add_test(NAME inflib.inf COMMAND inflib_inf_test)

# ---------------------------------------------------------------------------
# libFuzzer targets.  They are built and run briefly here so the harnesses
# keep compiling; CI does not do long fuzzing runs.
# ---------------------------------------------------------------------------
if(NOBLEOS_HOST_FUZZ)
    add_executable(cmlib_hive_fuzz
        fuzz/cmlib_hive_fuzz.c
        cmlib/host_support.c
        "${NOBLEOS_SOURCE_DIR}/sdk/tools/mkhive/rtl.c")
    target_include_directories(cmlib_hive_fuzz PRIVATE
        "${NOBLEOS_SOURCE_DIR}/sdk/tools/mkhive"
        "${NOBLEOS_SOURCE_DIR}/sdk/lib/rtl"
        "${NOBLEOS_SOURCE_DIR}/sdk/lib/inflib")
    target_compile_definitions(cmlib_hive_fuzz PRIVATE CMLIB_HOST MKHIVE_HOST)
    target_compile_options(cmlib_hive_fuzz PRIVATE -fshort-wchar -fsanitize=fuzzer)
    target_link_options(cmlib_hive_fuzz PRIVATE -fsanitize=fuzzer)
    target_link_libraries(cmlib_hive_fuzz PRIVATE cmlibhost unicode host_includes)

    add_executable(inflib_inf_fuzz fuzz/inflib_inf_fuzz.c)
    target_compile_definitions(inflib_inf_fuzz PRIVATE INFLIB_HOST)
    target_compile_options(inflib_inf_fuzz PRIVATE -fshort-wchar -fsanitize=fuzzer)
    target_link_options(inflib_inf_fuzz PRIVATE -fsanitize=fuzzer)
    target_link_libraries(inflib_inf_fuzz PRIVATE inflibhost unicode host_includes)

    add_executable(spec2def_spec_fuzz
        fuzz/spec2def_spec_fuzz.c
        "${NOBLEOS_SOURCE_DIR}/sdk/tools/spec2def/spec2def.c")
    target_compile_definitions(spec2def_spec_fuzz PRIVATE
        SPEC2DEF_NO_MAIN SPEC2DEF_FUZZ)
    target_compile_options(spec2def_spec_fuzz PRIVATE -fsanitize=fuzzer)
    target_link_options(spec2def_spec_fuzz PRIVATE -fsanitize=fuzzer)

    function(add_host_fuzz_test _name _corpus)
        # Fuzz from a copy in the build tree: libFuzzer writes the inputs it
        # finds into its corpus directory, and the source tree stays clean.
        set(_corpus_dir "${CMAKE_CURRENT_BINARY_DIR}/corpus/${_corpus}")
        file(MAKE_DIRECTORY "${_corpus_dir}")
        file(COPY "${CMAKE_CURRENT_SOURCE_DIR}/corpus/${_corpus}/"
             DESTINATION "${_corpus_dir}")

        add_test(NAME "fuzz.${_name}"
                 COMMAND $<TARGET_FILE:${_name}_fuzz> -runs=10000 -max_len=16384
                         -timeout=10 "${_corpus_dir}")
        set_tests_properties("fuzz.${_name}" PROPERTIES
            TIMEOUT 120
            ENVIRONMENT "ASAN_OPTIONS=detect_leaks=0:allocator_may_return_null=1;UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1")
    endfunction()

    add_host_fuzz_test(cmlib_hive cmlib_hive)
    add_host_fuzz_test(inflib_inf inflib_inf)
    add_host_fuzz_test(spec2def_spec spec2def_spec)
endif()
