
add_subdirectory(csr)
if(NOT ARCH STREQUAL "amd64")
    # x64 Windows has no NTVDM
    nobleos_desktop_subdirectory(mvdm)
endif()
add_subdirectory(win)
