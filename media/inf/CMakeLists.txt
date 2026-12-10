
list(APPEND INF_FILES
    audio.inf
    battery.inf
    bda.inf
    c_image.inf
    display.inf
    hal.inf
    hdc.inf
    input.inf
    keyboard.inf
    ks.inf
    kscaptur.inf
    legcydrv.inf
    machine.inf
    monitor.inf
    msmouse.inf
    ndisuio.inf
    NET_NIC.inf
    nettcpip.inf
    ports.inf
    scsi.inf
    shortcuts.inf
    unknown.inf
    usb.inf
    usbport.inf
    volume.inf
    wdmaudio.inf
    wmiacpi.inf)

list(APPEND UTF8_INF_FILES
    defltwk.inf
    font.inf
    intl.inf
    layout.inf)

# module name is used for a custom target creation, so we can put any unique name here
add_driver_inf(media_inf ${INF_FILES})

# Files that are added to reactos.cab keep the name of their path, so the
# filtered copies live in their own directory under their original names.
set(_profile_inf_dir "${CMAKE_CURRENT_BINARY_DIR}/profile_inf")

foreach(item ${UTF8_INF_FILES})
    nobleos_profile_inf("${CMAKE_CURRENT_SOURCE_DIR}/${item}"
        "${_profile_inf_dir}/${item}"
        media_inf_filter_${item} _profile_inf)
    add_cd_file(FILE "${_profile_inf}" TARGET media_inf_filter_${item}
                DESTINATION reactos/inf FOR all)
endforeach(item)

nobleos_profile_inf("${CMAKE_CURRENT_SOURCE_DIR}/syssetup.inf"
    "${_profile_inf_dir}/syssetup.inf"
    media_inf_filter_syssetup _syssetup_inf)
add_cd_file(FILE "${_syssetup_inf}" TARGET media_inf_filter_syssetup
            DESTINATION reactos/inf FOR all)

nobleos_profile_inf("${CMAKE_CURRENT_SOURCE_DIR}/shortcuts.inf"
    "${_profile_inf_dir}/shortcuts.inf"
    media_inf_filter_shortcuts _shortcuts_inf)
add_cd_file(FILE "${_shortcuts_inf}" TARGET media_inf_filter_shortcuts
            DESTINATION reactos/inf FOR all)
