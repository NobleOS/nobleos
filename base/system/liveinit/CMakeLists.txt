list(APPEND SOURCE
    liveinit.c)

add_executable(liveinit ${SOURCE})
target_link_libraries(liveinit wine ${PSEH_LIB})
set_module_type(liveinit win32gui UNICODE ENTRYPOINT wmainCRTStartup)
add_importlibs(liveinit advapi32 setupapi ole32 msvcrt kernel32 ntdll)
add_cd_file(TARGET liveinit DESTINATION reactos/system32 FOR all)
