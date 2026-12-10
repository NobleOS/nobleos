
list(APPEND LIBCNTPT_MISC_SOURCE
    misc/fltused.c
)


add_library(getopt misc/getopt.c)
target_compile_definitions(getopt PRIVATE _DLL __USE_CRTIMP)
add_dependencies(getopt psdk)
