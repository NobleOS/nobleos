
remove_definitions(-DWINVER=0x502 -D_WIN32_WINNT=0x502)
add_definitions(-DWINVER=0x0A00 -D_WIN32_WINNT=0x0A00 -DNTDDI_VERSION=0x0A000005)

list(APPEND SOURCE
    broadcast.c
    class.c
    clipboard.c
    combo.c
    cursoricon.c
    dce.c
    dde.c
    dialog.c
    edit.c
    generated.c
    input.c
    listbox.c
    menu.c
    monitor.c
    msg.c
    resource.c
    scroll.c
    static.c
    sysparams.c
    text.c
    uitools.c
    win.c
    winstation.c
    wsprintf.c)

list(APPEND PCH_SKIP_SOURCE
    testlist.c)

# llvm-rc doesn't support dialog control data, so the test that reads that data
# (test_dialog_custom_data in dialog.c) is expected to fail. Compile a copy of
# the resource with the control-data blocks stripped; the original is unchanged.
file(READ ${CMAKE_CURRENT_SOURCE_DIR}/resource.rc _user32_resource_rc)
string(REGEX REPLACE
    "([ \t]*CONTROL[^\n]*)\\{[ \t]*1,2,3,4,5[ \t]*\\}"
    "\\1"
    _user32_resource_rc "${_user32_resource_rc}")
set(USER32_WINETEST_RC ${CMAKE_CURRENT_BINARY_DIR}/resource.rc)
file(WRITE ${USER32_WINETEST_RC} "${_user32_resource_rc}")

add_executable(user32_winetest
    ${SOURCE}
    ${PCH_SKIP_SOURCE}
    ${USER32_WINETEST_RC})

# The bitmap resources are referenced relative to the .rc file, which is now in
# the build directory, so add the source directory to the RC include path.
target_include_directories(user32_winetest PRIVATE
    $<$<COMPILE_LANGUAGE:RC>:${CMAKE_CURRENT_SOURCE_DIR}>)

if(MSVC)
    target_compile_options(user32_winetest PRIVATE "/wd4005")
    target_compile_options(user32_winetest PRIVATE "/wd4024")
    target_compile_options(user32_winetest PRIVATE "/wd4047")
    target_compile_options(user32_winetest PRIVATE "/wd4098")
    remove_target_compile_option(user32_winetest "/we4477")
endif()

if(CMAKE_C_COMPILER_ID STREQUAL "GNU" OR CMAKE_C_COMPILER_ID STREQUAL "Clang")
    target_compile_options(user32_winetest PRIVATE
    -Wno-format
    -Wno-int-conversion)
endif()

target_compile_definitions(user32_winetest PRIVATE wcsicmp=_wcsicmp)
set_module_type(user32_winetest win32cui)
add_importlibs(user32_winetest user32 gdi32 advapi32 imm32 hid msvcrt kernel32 ntdll)
add_pch(user32_winetest precomp.h "${PCH_SKIP_SOURCE}")
add_rostests_file(TARGET user32_winetest)
