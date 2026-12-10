
list(APPEND SOURCE
    rtcapi.c
    rtcuserapi.c
)


add_asm_files(runtmchk_asm ${ASM_SOURCE})
add_library(runtmchk ${SOURCE} ${runtmchk_asm})
add_dependencies(runtmchk asm)
