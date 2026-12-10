
list(APPEND CRT_FLOAT_SOURCE
    ${LIBCNTPR_FLOAT_SOURCE}
    float/chgsign.c
    float/_controlfp_s.c
    float/copysign.c
    float/fpclass.c
    #float/fpecode.c
    float/scalb.c
)

if(ARCH STREQUAL "amd64")
    list(APPEND CRT_FLOAT_SOURCE
        float/amd64/_clearfp.c
        float/amd64/_control87.c
        float/amd64/_controlfp.c
        float/amd64/_fpreset.c
        float/amd64/_statusfp.c
        float/amd64/machfpcw.c
    )
    list(APPEND CRT_FLOAT_ASM_SOURCE
        float/amd64/getsetfpcw.S
    )
endif()
