
add_definitions(-DUSE_WINE_TODOS)

spec2def(testdll.dll testdll.spec)

add_library(imagehlp_testdll MODULE testdll.c ${CMAKE_CURRENT_BINARY_DIR}/testdll.def)
target_link_libraries(imagehlp_testdll wine)
set_module_type(imagehlp_testdll win32dll IMAGEBASE default)
add_importlibs(imagehlp_testdll ole32 oleaut32 shlwapi comdlg32 user32 msvcrt kernel32 ntdll)
add_rostests_file(TARGET imagehlp_testdll)

list(APPEND SOURCE
    image.c
    integrity.c
    testlist.c
    imagehlp.rc)

add_executable(imagehlp_winetest ${SOURCE})
add_dependencies(imagehlp_winetest imagehlp_testdll)
add_rc_target_dep(imagehlp.rc imagehlp_testdll imagehlp_testdll.dll)
set_module_type(imagehlp_winetest win32cui)
add_importlibs(imagehlp_winetest imagehlp psapi msvcrt kernel32 ntdll)
add_rostests_file(TARGET imagehlp_winetest)
