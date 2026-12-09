
add_definitions(
    -DUNICODE -D_UNICODE)
add_compile_definitions("$<${DBG_CONFIG_EXPR}:NDEBUG>")

include_directories(${REACTOS_SOURCE_DIR}/sdk/include/reactos/libs/sound)

list(APPEND SOURCE
    controls.c
    filter.c
    midi.c
    mixer.c
    sup.c
    wave.c
    topology.c
    precomp.h)

add_library(mmixer STATIC ${SOURCE})
add_pch(mmixer precomp.h SOURCE)
add_dependencies(mmixer bugcodes xdk)
target_include_directories(mmixer INTERFACE ${CMAKE_CURRENT_SOURCE_DIR})
