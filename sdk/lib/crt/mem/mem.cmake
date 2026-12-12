
list(APPEND LIBCNTPR_MEM_SOURCE
    mem/memccpy.c
    mem/memcmp.c
    mem/memicmp.c
)

    list(APPEND LIBCNTPR_MEM_SOURCE
        mem/memchr.c
        mem/memcpy.c
        mem/memmove.c
        mem/memset.c
    )
    if(CMAKE_C_COMPILER_ID STREQUAL "GNU")
        # Prevent GCC from optimizing loops in memcpy/memmove/memset back into
        # calls to memcpy/memmove/memset, causing infinite recursion at -O2.
        set_source_files_properties(mem/memcpy.c mem/memmove.c mem/memset.c
            PROPERTIES COMPILE_FLAGS "-fno-tree-loop-distribute-patterns")
    endif()

#list(APPEND CRT_MEM_SOURCE
#    ${LIBCNTPR_MEM_SOURCE}
#)

# Kernel-mode drivers such as fastfat and cdfs link their own memcmp.
# Should use RtlCompareMemory instead?
add_library(memcmp mem/memcmp.c)
add_dependencies(memcmp psdk)
