
add_definitions(
    -DNDIS51_MINIPORT
    -DNDIS_MINIPORT_DRIVER)

list(APPEND SOURCE
    dc21x4.c
    dc21x4.h
    dc21x4hw.h
    debug.h
    eeprom.c
    eeprom.h
    eeprom_data.c
    hardware.c
    init.c
    interrupt.c
    media.c
    media040.c
    media041.c
    media140.c
    media143.c
    phy.c
    power.c
    requests.c
    send.c
    util.h)

add_library(dc21x4 MODULE ${SOURCE} dc21x4.rc)
target_sources(dc21x4 PRIVATE "$<${DBG_CONFIG_EXPR}:${CMAKE_CURRENT_SOURCE_DIR}/debug.c>")
target_link_libraries(dc21x4 "$<${DBG_CONFIG_EXPR}:memcmp>")
add_pch(dc21x4 dc21x4.h SOURCE)
set_module_type(dc21x4 kernelmodedriver)
add_importlibs(dc21x4 ndis ntoskrnl hal)
add_cd_file(TARGET dc21x4 DESTINATION reactos/system32/drivers FOR all)
add_driver_inf(dc21x4 net21x4.inf)
