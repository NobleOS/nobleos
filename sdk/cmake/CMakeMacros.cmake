
function(add_dependency_node _node)
    if(GENERATE_DEPENDENCY_GRAPH)
        get_target_property(_type ${_node} TYPE)
        if(_type MATCHES SHARED_LIBRARY|MODULE_LIBRARY OR ${_node} MATCHES ntoskrnl)
            file(APPEND ${REACTOS_BINARY_DIR}/dependencies.graphml "    <node id=\"${_node}\"/>\n")
        endif()
     endif()
endfunction()

function(add_dependency_edge _source _target)
    if(GENERATE_DEPENDENCY_GRAPH)
        get_target_property(_type ${_source} TYPE)
        if(_type MATCHES SHARED_LIBRARY|MODULE_LIBRARY)
            file(APPEND ${REACTOS_BINARY_DIR}/dependencies.graphml "    <edge source=\"${_source}\" target=\"${_target}\"/>\n")
        endif()
    endif()
endfunction()

function(add_dependency_header)
    if(GENERATE_DEPENDENCY_GRAPH)
        file(WRITE ${REACTOS_BINARY_DIR}/dependencies.graphml "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<graphml>\n  <graph id=\"ReactOS dependencies\" edgedefault=\"directed\">\n")
    endif()
endfunction()

function(add_dependency_footer)
    if(GENERATE_DEPENDENCY_GRAPH)
        add_dependency_node(ntdll)
        file(APPEND ${REACTOS_BINARY_DIR}/dependencies.graphml "  </graph>\n</graphml>\n")
    endif()
endfunction()

function(add_message_headers _type)
    if(${_type} STREQUAL UNICODE)
        set(_flag "-U")
    else()
        set(_flag "-A")
    endif()
    if(CMAKE_RC_COMPILER MATCHES "llvm-rc")
        # llvm-rc treats the MESSAGETABLE keyword as a string resource type
        # instead of RT_MESSAGETABLE (ID 11), so FormatMessage cannot find
        # the table. Rewrite windmc's output to use the numeric type.
        set(_llvm_rc_message_fix ${CMAKE_BINARY_DIR}/CMakeFiles/fix_messagetable.cmake)
        file(WRITE "${_llvm_rc_message_fix}" [=[
file(READ "${rc}" _content)
string(REPLACE "MESSAGETABLE" "11" _content "${_content}")
file(WRITE "${rc}" "${_content}")
]=])
    endif()
    foreach(_file ${ARGN})
        get_filename_component(_file_name ${_file} NAME_WE)
        set(_converted_file ${CMAKE_CURRENT_BINARY_DIR}/${_file}) ## ${_file_name}.mc
        set(_source_file ${CMAKE_CURRENT_SOURCE_DIR}/${_file})    ## ${_file_name}.mc
        utf16le_convert(${_source_file} ${_converted_file} nobom)
        macro_mc(${_flag} ${_converted_file})
        if(CMAKE_RC_COMPILER MATCHES "llvm-rc")
            set(_fix_message_table COMMAND "${CMAKE_COMMAND}"
                "-Drc=${CMAKE_CURRENT_BINARY_DIR}/${_file_name}.rc"
                -P "${_llvm_rc_message_fix}")
        else()
            set(_fix_message_table)
        endif()
        add_custom_command(
            OUTPUT ${CMAKE_CURRENT_BINARY_DIR}/${_file_name}.h ${CMAKE_CURRENT_BINARY_DIR}/${_file_name}.rc
            COMMAND ${COMMAND_MC}
            ${_fix_message_table}
            DEPENDS "${_converted_file}")
        set_source_files_properties(
            ${CMAKE_CURRENT_BINARY_DIR}/${_file_name}.h ${CMAKE_CURRENT_BINARY_DIR}/${_file_name}.rc
            PROPERTIES GENERATED TRUE)
        add_custom_target(${_file_name} ALL DEPENDS ${CMAKE_CURRENT_BINARY_DIR}/${_file_name}.h ${CMAKE_CURRENT_BINARY_DIR}/${_file_name}.rc)
    endforeach()
endfunction()

function(add_link name path)
    cmake_parse_arguments(_LINK "MINIMIZE" "WORKDIR;CMDLINE_ARGS;ICON;ICON_INDEX;GUID" "" ${ARGN})

    if(DEFINED _LINK_WORKDIR)
        set(_LINK_WORKDIR -w "${_LINK_WORKDIR}")
    endif()
    if(DEFINED _LINK_CMDLINE_ARGS)
        set(_LINK_CMDLINE_ARGS -c "${_LINK_CMDLINE_ARGS}")
    endif()

    if(DEFINED _LINK_ICON)
        #set(_LINK_ICON -i "${_LINK_ICON}")
        #if(DEFINED _LINK_ICON_INDEX)
        #    set(_LINK_ICON "${_LINK_ICON},${_LINK_ICON_INDEX}")
        #endif()
        if(DEFINED _LINK_ICON_INDEX)
            set(_LINK_ICON -i "${_LINK_ICON},${_LINK_ICON_INDEX}")
        else()
            set(_LINK_ICON -i "${_LINK_ICON}")
        endif()
    elseif(DEFINED _LINK_ICON_INDEX)
        set(_LINK_ICON -i ${_LINK_ICON_INDEX})
    endif()

    if(DEFINED _LINK_GUID)
        set(_LINK_GUID -g "${_LINK_GUID}")
    endif()

    if(_LINK_MINIMIZE)
        set(_LINK_MINIMIZE -m)
    else()
        set(_LINK_MINIMIZE)
    endif()

    add_custom_command(
        OUTPUT ${CMAKE_CURRENT_BINARY_DIR}/${name}.lnk
        COMMAND native-mkshelllink -o ${CMAKE_CURRENT_BINARY_DIR}/${name}.lnk ${_LINK_WORKDIR} ${_LINK_CMDLINE_ARGS} ${_LINK_ICON} ${_LINK_GUID} ${_LINK_MINIMIZE} ${path}
        DEPENDS native-mkshelllink
        VERBATIM)
endfunction()


function(add_cd_file)
    cmake_parse_arguments(_CD "NO_CAB" "DESTINATION;NAME_ON_CD;TARGET" "FILE;FOR" ${ARGN})
    if(NOT (_CD_TARGET OR _CD_FILE))
        message(FATAL_ERROR "You must provide a target or a file to install!")
    endif()

    if(NOT _CD_DESTINATION)
        message(FATAL_ERROR "You must provide a destination")
    elseif(${_CD_DESTINATION} STREQUAL root)
        set(_CD_DESTINATION "")
    endif()

    if(NOT _CD_FOR)
        message(FATAL_ERROR "You must provide a cd name (or \"all\" for all of them) to install the file on!")
    endif()

    # get file if we need to
    if(NOT _CD_FILE)
        set(_CD_FILE "$<TARGET_FILE:${_CD_TARGET}>")
        if(NOT _CD_NAME_ON_CD)
            set(_CD_NAME_ON_CD "$<TARGET_FILE_NAME:${_CD_TARGET}>")
        endif()
    endif()

    # do we add it to all CDs?
    list(FIND _CD_FOR "all" __cd)
    if(NOT __cd EQUAL -1)
        list(REMOVE_ITEM _CD_FOR "all")
        list(APPEND _CD_FOR "bootcd;livecd;testcd")
    endif()

    # do we add it to bootcd?
    list(FIND _CD_FOR bootcd __cd)
    if(NOT __cd EQUAL -1)
        # Only files that need a boot CD path different from their LiveImage
        # path are listed directly; the LiveImage file list is merged into the
        # BootCD list by create_iso_lists().
        if(_CD_NO_CAB)
            # directly on cd - replace the "reactos/" directory name by the current build architecture name
            # WARNING: CMake REGEXes are always case-sensitive!
            string(REGEX REPLACE "^reactos([\\\\/]+|$)" "${ARCH}\\1" _CD_ARCH_DESTINATION "${_CD_DESTINATION}")
            foreach(item ${_CD_FILE})
                if(_CD_NAME_ON_CD)
                    # rename it in the cd tree
                    set(__file ${_CD_NAME_ON_CD})
                else()
                    get_filename_component(__file ${item} NAME)
                endif()
                set_property(GLOBAL APPEND PROPERTY BOOTCD_FILE_LIST "${_CD_ARCH_DESTINATION}/${__file}=${item}")
            endforeach()
            # manage dependency
            if(_CD_TARGET)
                add_dependencies(bootcd ${_CD_TARGET} registry_inf)
            endif()
        endif()
    endif() #end bootcd

    # do we add it to livecd?
    list(FIND _CD_FOR livecd __cd)
    if(NOT __cd EQUAL -1)
        # manage dependency
        if(_CD_TARGET)
            add_dependencies(livecd ${_CD_TARGET} registry_inf)
        endif()
        foreach(item ${_CD_FILE})
            if(_CD_NAME_ON_CD)
                # rename it in the cd tree
                set(__file ${_CD_NAME_ON_CD})
            else()
                get_filename_component(__file ${item} NAME)
            endif()
            set_property(GLOBAL APPEND PROPERTY LIVECD_FILE_LIST "${_CD_DESTINATION}/${__file}=${item}")
        endforeach()
    endif() #end livecd

    # do we add it to testcd?
    list(FIND _CD_FOR testcd __cd)
    if(NOT __cd EQUAL -1)
        # Only files with their own test CD path are listed directly; the
        # LiveImage file list is merged into the TestCD list by
        # create_iso_lists().
        if(_CD_NO_CAB)
            # directly on cd - replace the "reactos/" directory name by the current build architecture name
            # WARNING: CMake REGEXes are always case-sensitive!
            string(REGEX REPLACE "^reactos([\\\\/]+|$)" "${ARCH}\\1" _CD_ARCH_DESTINATION "${_CD_DESTINATION}")
            foreach(item ${_CD_FILE})
                if(_CD_NAME_ON_CD)
                    # rename it in the cd tree
                    set(__file ${_CD_NAME_ON_CD})
                else()
                    get_filename_component(__file ${item} NAME)
                endif()
                set_property(GLOBAL APPEND PROPERTY TESTCD_FILE_LIST "${_CD_ARCH_DESTINATION}/${__file}=${item}")
            endforeach()
            # manage dependency
            if(_CD_TARGET)
                add_dependencies(testcd ${_CD_TARGET} registry_inf)
            endif()
        endif()
    endif() #end testcd
endfunction()

function(create_iso_lists)
if(FALSE) ## Disabled until we want a RAMDISK ISO
    # Add the LiveImage into the BootCD
    add_cd_file(
        TARGET livecd
        FILE ${CMAKE_CURRENT_BINARY_DIR}/liveimg.iso
        DESTINATION root
        NO_CAB FOR bootcd)
endif()

    # Write the LiveImage file list
    get_property(_filelist GLOBAL PROPERTY LIVECD_FILE_LIST)
    string(REPLACE ";" "\n" _filelist "${_filelist}")
    file(APPEND ${REACTOS_BINARY_DIR}/boot/livecd.cmake.lst "${_filelist}")
    unset(_filelist)
    file(GENERATE
         OUTPUT ${REACTOS_BINARY_DIR}/boot/livecd.$<CONFIG>.lst
         INPUT ${REACTOS_BINARY_DIR}/boot/livecd.cmake.lst)

    # Write the BootCD file list
    get_property(_filelist GLOBAL PROPERTY BOOTCD_FILE_LIST)
    string(REPLACE ";" "\n" _filelist "${_filelist}")
    file(APPEND ${REACTOS_BINARY_DIR}/boot/bootcd.cmake.lst "${_filelist}")
    unset(_filelist)
    # Also, append the file contents list of the LiveImage to the BootCD file list
    file(APPEND ${REACTOS_BINARY_DIR}/boot/bootcd.cmake.lst "\n")
    file(READ ${REACTOS_BINARY_DIR}/boot/livecd.cmake.lst _filelist)
    file(APPEND ${REACTOS_BINARY_DIR}/boot/bootcd.cmake.lst "${_filelist}")
    unset(_filelist)
    file(GENERATE
         OUTPUT ${REACTOS_BINARY_DIR}/boot/bootcd.$<CONFIG>.lst
         INPUT ${REACTOS_BINARY_DIR}/boot/bootcd.cmake.lst)

    # Write the BootCDRegTest file list.  The test CD boots the same live
    # image as the boot CD, so it carries the LiveImage tree as well.  Its
    # live hives come from TESTCD_HIVE_FILE_LIST instead: they hold the
    # test-only startup data that must not be on the boot CD.
    get_property(_filelist GLOBAL PROPERTY TESTCD_FILE_LIST)
    string(REPLACE ";" "\n" _filelist "${_filelist}")
    file(APPEND ${REACTOS_BINARY_DIR}/boot/testcd.cmake.lst "${_filelist}")
    unset(_filelist)

    # Read the file rather than the property: it also holds the profile
    # directories and reactos/TEMP that boot_images.cmake appends directly.
    file(READ ${REACTOS_BINARY_DIR}/boot/livecd.cmake.lst _livecd_list)
    string(REPLACE "\n" ";" _livecd_filelist "${_livecd_list}")
    get_property(_testcd_hive_filelist GLOBAL PROPERTY TESTCD_HIVE_FILE_LIST)
    set(_testcd_live_filelist "")
    foreach(_entry ${_livecd_filelist})
        if(NOT _entry MATCHES "=")
            continue()
        endif()
        if(_entry MATCHES "^reactos/system32/config/(system|software|default|sam|security)=")
            continue()
        endif()
        string(APPEND _testcd_live_filelist "${_entry}\n")
    endforeach()
    foreach(_entry ${_testcd_hive_filelist})
        string(APPEND _testcd_live_filelist "${_entry}\n")
    endforeach()
    file(APPEND ${REACTOS_BINARY_DIR}/boot/testcd.cmake.lst
         "\n${_testcd_live_filelist}")
    unset(_testcd_live_filelist)
    file(GENERATE
         OUTPUT ${REACTOS_BINARY_DIR}/boot/testcd.$<CONFIG>.lst
         INPUT ${REACTOS_BINARY_DIR}/boot/testcd.cmake.lst)
endfunction()

# Create module_clean targets
function(add_clean_target _target)
    set(_clean_working_directory ${CMAKE_CURRENT_BINARY_DIR})
    if(CMAKE_GENERATOR STREQUAL "Unix Makefiles" OR CMAKE_GENERATOR STREQUAL "MinGW Makefiles")
        set(_clean_command make clean)
    elseif(CMAKE_GENERATOR STREQUAL "NMake Makefiles")
        set(_clean_command nmake /nologo clean)
    elseif(CMAKE_GENERATOR STREQUAL "Ninja")
        set(_clean_command ninja -t clean ${_target})
        set(_clean_working_directory ${REACTOS_BINARY_DIR})
    elseif(CMAKE_GENERATOR STREQUAL "Ninja Multi-Config")
        set(_clean_command ninja -f build-$<CONFIG>.ninja -t clean ${_target})
        set(_clean_working_directory ${REACTOS_BINARY_DIR})
    endif()
    add_custom_target(${_target}_clean
        COMMAND ${_clean_command}
        WORKING_DIRECTORY ${_clean_working_directory}
        COMMENT "Cleaning ${_target}")
endfunction()

function(add_library name)
    _add_library(${name} ${ARGN})
    add_clean_target(${name})
    # cmake adds a module_EXPORTS define when compiling a module or a shared library. We don't use that.
    get_target_property(_type ${name} TYPE)
    if(_type MATCHES SHARED_LIBRARY|MODULE_LIBRARY)
        set_target_properties(${name} PROPERTIES DEFINE_SYMBOL "")
    endif()
endfunction()

function(add_executable name)
    _add_executable(${name} ${ARGN})
    add_clean_target(${name})
endfunction()

if(CMAKE_HOST_SYSTEM_NAME STREQUAL "Windows")
    function(concatenate_files _output _file1)
        file(TO_NATIVE_PATH "${_output}" _real_output)
        file(TO_NATIVE_PATH "${_file1}" _file_list)
        foreach(_file ${ARGN})
            file(TO_NATIVE_PATH "${_file}" _real_file)
            set(_file_list "${_file_list} + ${_real_file}")
        endforeach()
        add_custom_command(
            OUTPUT ${_output}
            COMMAND cmd.exe /C "copy /Y /B ${_file_list} ${_real_output} > nul"
            DEPENDS ${_file1} ${ARGN})
    endfunction()
else()
    macro(concatenate_files _output)
        add_custom_command(
            OUTPUT ${_output}
            COMMAND cat ${ARGN} > ${_output}
            DEPENDS ${ARGN})
    endmacro()
endif()

function(add_importlibs _module)
    add_dependency_node(${_module})
    foreach(LIB ${ARGN})
        target_link_libraries(${_module} lib${LIB})
        add_dependency_edge(${_module} ${LIB})
    endforeach()
endfunction()

# Some helper lists
list(APPEND VALID_MODULE_TYPES kernel kerneldll kernelmodedriver kmdfdriver wdmdriver nativecui nativedll win32cui win32gui win32dll win32ocx cpl module)
list(APPEND KERNEL_MODULE_TYPES kernel kerneldll kernelmodedriver kmdfdriver wdmdriver)
list(APPEND NATIVE_MODULE_TYPES kernel kerneldll kernelmodedriver kmdfdriver wdmdriver nativecui nativedll)

# Signs a driver if it is kernelmodedriver or wdmdriver if the cert exists
function(sign_driver_if_needed TARGET)
    get_target_property(_type ${TARGET} REACTOS_MODULE_TYPE)
    if(NOT _type)
        message(STATUS "sign_driver_if_needed: No REACTOS_MODULE_TYPE for ${TARGET}")
        return()
    endif()
    if(NOT (_type STREQUAL "kernelmodedriver" OR _type STREQUAL "wdmdriver"))
        return()
    endif()
    if(NOT MSVC)
        return()
    endif()
    if(NOT EXISTS "C:/ReactOSCerts/ReactOSDevCert.cer")
        return()
    endif()
    # Get output file name
    get_target_property(_output_name ${TARGET} OUTPUT_NAME)
    if(NOT _output_name)
        set(_output_name ${TARGET})
    endif()
    set(_driver_path "${CMAKE_CURRENT_BINARY_DIR}/${_output_name}.sys")
    set(_driver_path "$<TARGET_FILE:${TARGET}>")
    add_custom_command(TARGET ${TARGET} POST_BUILD
        COMMAND SignTool sign /v /fd sha1 /s PrivateCertStore /n reactos.org /t http://timestamp.digicert.com "${_driver_path}"
        COMMENT "Signing driver: ${_driver_path}")
endfunction()

# Example usage after driver target creation:
# add_library(my_driver ...)
# set_module_type(my_driver kernelmodedriver)
# sign_driver_if_needed(my_driver)

function(set_module_type MODULE TYPE)
    cmake_parse_arguments(__module "UNICODE" "IMAGEBASE" "ENTRYPOINT" ${ARGN})

    if(__module_UNPARSED_ARGUMENTS)
        message(STATUS "set_module_type : unparsed arguments ${__module_UNPARSED_ARGUMENTS}, module : ${MODULE}")
    endif()

    # Check this is a type that we know
    if (NOT TYPE IN_LIST VALID_MODULE_TYPES)
        message(FATAL_ERROR "Unknown type ${TYPE} for module ${MODULE}")
    endif()

    # Set our target property
    set_target_properties(${MODULE} PROPERTIES REACTOS_MODULE_TYPE ${TYPE})

    # Add the module to the module group list, if it is defined
    if(DEFINED CURRENT_MODULE_GROUP)
        set_property(GLOBAL APPEND PROPERTY ${CURRENT_MODULE_GROUP}_MODULE_LIST "${MODULE}")
    endif()

    # Set subsystem.
    if(TYPE IN_LIST NATIVE_MODULE_TYPES)
        set_subsystem(${MODULE} native)
    elseif(${TYPE} STREQUAL win32cui)
        set_subsystem(${MODULE} console)
    elseif(${TYPE} STREQUAL win32gui)
        set_subsystem(${MODULE} windows)
    endif()

    # Set unicode definitions
    if(__module_UNICODE)
        target_compile_definitions(${MODULE} PRIVATE UNICODE _UNICODE)
    endif()

    # Set entry point
    if(__module_ENTRYPOINT OR (__module_ENTRYPOINT STREQUAL "0"))
        set_entrypoint(${MODULE} ${__module_ENTRYPOINT})
    elseif(${TYPE} STREQUAL nativecui)
        set_entrypoint(${MODULE} NtProcessStartup 4)
    elseif(${TYPE} STREQUAL win32cui)
        if(__module_UNICODE)
            set_entrypoint(${MODULE} wmainCRTStartup)
        else()
            set_entrypoint(${MODULE} mainCRTStartup)
        endif()
    elseif(${TYPE} STREQUAL win32gui)
        if(__module_UNICODE)
            set_entrypoint(${MODULE} wWinMainCRTStartup)
        else()
            set_entrypoint(${MODULE} WinMainCRTStartup)
        endif()
    elseif((${TYPE} STREQUAL win32dll) OR (${TYPE} STREQUAL win32ocx)
            OR (${TYPE} STREQUAL cpl))
        set_entrypoint(${MODULE} DllMainCRTStartup 12)
    elseif((${TYPE} STREQUAL kernelmodedriver) OR (${TYPE} STREQUAL wdmdriver))
        set_entrypoint(${MODULE} DriverEntry 8)
    elseif(${TYPE} STREQUAL kmdfdriver)
        set_entrypoint(${MODULE} FxDriverEntry 8)
    elseif(${TYPE} STREQUAL nativedll)
        set_entrypoint(${MODULE} DllMain 12)
    elseif(TYPE STREQUAL kernel)
        set_entrypoint(${MODULE} KiSystemStartup 4)
    elseif(${TYPE} STREQUAL module)
        set_entrypoint(${MODULE} 0)
    endif()

    # Set base address
    # Use 'IMAGEBASE default' to skip these set_image_base(), especially for win32dll test files
    if(__module_IMAGEBASE)
        if(NOT ${__module_IMAGEBASE} STREQUAL "default")
            set_image_base(${MODULE} ${__module_IMAGEBASE})
        endif()
    elseif(${TYPE} STREQUAL win32dll)
        if(DEFINED baseaddress_${MODULE})
            set_image_base(${MODULE} ${baseaddress_${MODULE}})
        else()
            message(STATUS "${MODULE} has no base address")
        endif()
    elseif(TYPE IN_LIST KERNEL_MODULE_TYPES)
        if(ARCH STREQUAL "arm64")
            # ARM64 images must be based above 4GB
            if(TYPE STREQUAL kerneldll)
                set_image_base(${MODULE} 0x1C0000000)
            else()
                set_image_base(${MODULE} 0x140000000)
            endif()
        # special case for kernel
        elseif (TYPE STREQUAL kernel)
            set_image_base(${MODULE} 0x00400000)
        else()
            set_image_base(${MODULE} 0x00010000)
        endif()
    endif()

    # Now do some stuff which is specific to each type
    if(TYPE IN_LIST KERNEL_MODULE_TYPES)
        add_dependencies(${MODULE} bugcodes xdk)
        if((${TYPE} STREQUAL kernelmodedriver) OR
           (${TYPE} STREQUAL kmdfdriver) OR
           (${TYPE} STREQUAL wdmdriver))
            set_target_properties(${MODULE} PROPERTIES SUFFIX ".sys")
            sign_driver_if_needed(${MODULE})
        endif()
    endif()

    if(TYPE STREQUAL kernel)
        # Kernels are executables with exports
        set_target_properties(${MODULE}
            PROPERTIES
            ENABLE_EXPORTS TRUE
            DEFINE_SYMBOL "")
    endif()

    if(TYPE STREQUAL kmdfdriver)
        target_include_directories(${MODULE} PUBLIC ${REACTOS_SOURCE_DIR}/sdk/include/wdf/kmdf/1.17)
        add_importlibs(${MODULE} wdfldr)
        target_link_libraries(${MODULE} wdfdriverentry)
    endif()

    if(${TYPE} STREQUAL win32ocx)
        set_target_properties(${MODULE} PROPERTIES SUFFIX ".ocx")
    endif()

    if(${TYPE} STREQUAL cpl)
        set_target_properties(${MODULE} PROPERTIES SUFFIX ".cpl")
    endif()

    # Do compiler specific stuff
    set_module_type_toolchain(${MODULE} ${TYPE})
endfunction()

function(start_module_group __name)
    if(DEFINED CURRENT_MODULE_GROUP)
        message(FATAL_ERROR "CURRENT_MODULE_GROUP is already set ('${CURRENT_MODULE_GROUP}')")
    endif()
    set(CURRENT_MODULE_GROUP ${__name} PARENT_SCOPE)
endfunction()

function(end_module_group)
    get_property(__modulelist GLOBAL PROPERTY ${CURRENT_MODULE_GROUP}_MODULE_LIST)
    add_custom_target(${CURRENT_MODULE_GROUP})
    foreach(__module ${__modulelist})
        add_dependencies(${CURRENT_MODULE_GROUP} ${__module})
    endforeach()
    set(CURRENT_MODULE_GROUP PARENT_SCOPE)
endfunction()

function(utf16le_convert _in _out)
    add_custom_command(OUTPUT "${_out}"
                       COMMAND native-utf16le "${_in}" "${_out}" ${ARGN}
                       DEPENDS native-utf16le "${_in}")
    set_source_files_properties("${_out}" PROPERTIES GENERATED TRUE)
endfunction()

function(preprocess_file __in __out)
    set(__arg ${__in})
    foreach(__def ${ARGN})
        list(APPEND __arg -D${__def})
    endforeach()
    if(MSVC)
        add_custom_command(OUTPUT ${_out}
            COMMAND ${CMAKE_C_COMPILER} /EP ${__arg}
            DEPENDS ${__in})
    else()
        add_custom_command(OUTPUT ${_out}
            COMMAND ${CMAKE_C_COMPILER} -E ${__arg}
            DEPENDS ${__in})
    endif()
endfunction()

function(get_includes OUTPUT_VAR)
    get_directory_property(_includes INCLUDE_DIRECTORIES)
    foreach(arg ${_includes})
        list(APPEND __tmp_var -I${arg})
    endforeach()
    set(${OUTPUT_VAR} ${__tmp_var} PARENT_SCOPE)
endfunction()

function(get_defines OUTPUT_VAR)
    get_directory_property(_defines COMPILE_DEFINITIONS)
    foreach(arg ${_defines})
        # Skip generator expressions
        if (NOT arg MATCHES [[^\$<.*>$]])
            list(APPEND __tmp_var -D${arg})
        endif()
    endforeach()
    set(${OUTPUT_VAR} ${__tmp_var} PARENT_SCOPE)
endfunction()

function(add_registry_inf)
    # Add to the inf files list
    foreach(_file ${ARGN})
        set(_source_file "${CMAKE_CURRENT_SOURCE_DIR}/${_file}")
        set_property(GLOBAL APPEND PROPERTY REGISTRY_INF_LIST ${_source_file})
    endforeach()
endfunction()

function(add_testcd_registry_inf)
    # Add to the inf files used only for the TestCD's live hives, so test
    # startup data stays off the boot CD's image.
    foreach(_file ${ARGN})
        set(_source_file "${CMAKE_CURRENT_SOURCE_DIR}/${_file}")
        set_property(GLOBAL APPEND PROPERTY TESTCD_REGISTRY_INF_LIST ${_source_file})
    endforeach()
endfunction()

function(create_registry_hives)

    # Shortcut to the registry.inf file
    set(_registry_inf "${CMAKE_BINARY_DIR}/boot/bootdata/registry.inf")

    # Get the list of inf files
    get_property(_inf_files GLOBAL PROPERTY REGISTRY_INF_LIST)

    # Convert files to utf16le. The core profile first drops static entries
    # that name a desktop-only binary from every hive INF.
    foreach(_file ${_inf_files})
        get_filename_component(_file_name ${_file} NAME_WE)
        file(RELATIVE_PATH _subdir ${CMAKE_SOURCE_DIR} ${_file})
        get_filename_component(_subdir ${_subdir}  DIRECTORY)
        set(_converted_file ${CMAKE_BINARY_DIR}/${_subdir}/${_file_name}_utf16.inf)
        if(NOBLEOS_PROFILE STREQUAL "core")
            string(SHA1 _file_hash "${_file}")
            set(_filtered_file ${CMAKE_BINARY_DIR}/${_subdir}/${_file_name}_profile.inf)
            nobleos_profile_inf(${_file} ${_filtered_file}
                registry_inf_filter_${_file_hash} _profile_source)
            utf16le_convert(${_profile_source} ${_converted_file})
        else()
            utf16le_convert(${_file} ${_converted_file})
        endif()
        list(APPEND _converted_files ${_converted_file})
    endforeach()

    # Concatenate all registry files to registry.inf
    concatenate_files(${_registry_inf} ${_converted_files})

    # Add registry.inf to bootcd
    add_custom_target(registry_inf DEPENDS ${_registry_inf})
    add_cd_file(TARGET registry_inf
                FILE ${_registry_inf}
                DESTINATION reactos
                NO_CAB FOR bootcd testcd)

    # BootCD setup system hive
    add_custom_command(
        OUTPUT ${CMAKE_BINARY_DIR}/boot/bootdata/SETUPREG.HIV
        COMMAND native-mkhive -h:SETUPREG -u -d:${CMAKE_BINARY_DIR}/boot/bootdata ${_registry_inf} ${CMAKE_SOURCE_DIR}/boot/bootdata/setupreg.inf
        DEPENDS native-mkhive ${_registry_inf})

    add_custom_target(bootcd_hives
        DEPENDS ${CMAKE_BINARY_DIR}/boot/bootdata/SETUPREG.HIV)

    add_cd_file(
        FILE ${CMAKE_BINARY_DIR}/boot/bootdata/SETUPREG.HIV
        TARGET bootcd_hives
        DESTINATION reactos
        NO_CAB FOR bootcd testcd)

    # LiveCD hives
    list(APPEND _livecd_inf_files
        ${_registry_inf}
        ${CMAKE_SOURCE_DIR}/boot/bootdata/livecd.inf
        ${CMAKE_SOURCE_DIR}/boot/bootdata/caroots.inf)
    list(APPEND _livecd_inf_files
        ${CMAKE_SOURCE_DIR}/boot/bootdata/hiveinst.inf)

    add_custom_command(
        OUTPUT ${CMAKE_BINARY_DIR}/boot/bootdata/system
               ${CMAKE_BINARY_DIR}/boot/bootdata/software
               ${CMAKE_BINARY_DIR}/boot/bootdata/default
               ${CMAKE_BINARY_DIR}/boot/bootdata/sam
               ${CMAKE_BINARY_DIR}/boot/bootdata/security
        COMMAND native-mkhive -h:SYSTEM,SOFTWARE,DEFAULT,SAM,SECURITY -d:${CMAKE_BINARY_DIR}/boot/bootdata ${_livecd_inf_files}
        DEPENDS native-mkhive ${_livecd_inf_files})

    add_custom_target(livecd_hives
        DEPENDS ${CMAKE_BINARY_DIR}/boot/bootdata/system
                ${CMAKE_BINARY_DIR}/boot/bootdata/software
                ${CMAKE_BINARY_DIR}/boot/bootdata/default
                ${CMAKE_BINARY_DIR}/boot/bootdata/sam
                ${CMAKE_BINARY_DIR}/boot/bootdata/security)

    add_cd_file(
        FILE ${CMAKE_BINARY_DIR}/boot/bootdata/system
             ${CMAKE_BINARY_DIR}/boot/bootdata/software
             ${CMAKE_BINARY_DIR}/boot/bootdata/default
             ${CMAKE_BINARY_DIR}/boot/bootdata/sam
             ${CMAKE_BINARY_DIR}/boot/bootdata/security
        TARGET livecd_hives
        DESTINATION reactos/system32/config
        FOR livecd)

    # TestCD live hives: the LiveImage hives plus the TestCD-only data (the
    # Run value that starts the shard launcher from the test disk).  They are
    # built separately so the boot CD's image stays free of test data.
    get_property(_testcd_inf_files GLOBAL PROPERTY TESTCD_REGISTRY_INF_LIST)
    if(_testcd_inf_files)
        set(_testcd_hive_dir "${CMAKE_BINARY_DIR}/boot/bootdata/testcd")
        set(_testcd_hive_deps ${_livecd_inf_files} ${_testcd_inf_files})
        add_custom_command(
            OUTPUT ${_testcd_hive_dir}/system
                   ${_testcd_hive_dir}/software
                   ${_testcd_hive_dir}/default
                   ${_testcd_hive_dir}/sam
                   ${_testcd_hive_dir}/security
            COMMAND ${CMAKE_COMMAND} -E make_directory ${_testcd_hive_dir}
            COMMAND native-mkhive -h:SYSTEM,SOFTWARE,DEFAULT,SAM,SECURITY
                    -d:${_testcd_hive_dir} ${_testcd_hive_deps}
            DEPENDS native-mkhive ${_testcd_hive_deps})

        add_custom_target(testcd_hives
            DEPENDS ${_testcd_hive_dir}/system
                    ${_testcd_hive_dir}/software
                    ${_testcd_hive_dir}/default
                    ${_testcd_hive_dir}/sam
                    ${_testcd_hive_dir}/security)

        foreach(_hive system software default sam security)
            set_property(GLOBAL APPEND PROPERTY TESTCD_HIVE_FILE_LIST
                "reactos/system32/config/${_hive}=${_testcd_hive_dir}/${_hive}")
        endforeach()
    endif()

    # BCD hive (for EFI-compatible platforms)
    add_custom_command(
        OUTPUT ${CMAKE_BINARY_DIR}/boot/bootdata/BCD
        COMMAND native-mkhive -h:BCD -u -d:${CMAKE_BINARY_DIR}/boot/bootdata ${CMAKE_BINARY_DIR}/boot/bootdata/hivebcd_utf16.inf
        DEPENDS native-mkhive ${CMAKE_BINARY_DIR}/boot/bootdata/hivebcd_utf16.inf)

    add_custom_target(bcd_hive
        DEPENDS ${CMAKE_BINARY_DIR}/boot/bootdata/BCD)

    add_cd_file(
        FILE ${CMAKE_BINARY_DIR}/boot/bootdata/BCD
        TARGET bcd_hive
        DESTINATION efi/boot
        NO_CAB FOR bootcd testcd)

endfunction()

function(add_driver_inf _module)
    # Add to the inf files list. In the core profile, drop static entries that
    # name a desktop-only binary from the driver INF.
    foreach(_file ${ARGN})
        set(_converted_item ${CMAKE_CURRENT_BINARY_DIR}/${_file})
        set(_source_item ${CMAKE_CURRENT_SOURCE_DIR}/${_file})
        string(SHA1 _file_hash "${_module}${_file}")
        nobleos_profile_inf(${_source_item}
            ${CMAKE_CURRENT_BINARY_DIR}/${_file}_profile.inf
            ${_module}_inf_filter_${_file_hash} _profile_source)
        utf16le_convert(${_profile_source} ${_converted_item})
        list(APPEND _converted_inf_files ${_converted_item})
    endforeach()

    add_custom_target(${_module}_inf_files DEPENDS ${_converted_inf_files})
    add_cd_file(FILE ${_converted_inf_files} TARGET ${_module}_inf_files DESTINATION reactos/inf FOR all)
endfunction()

function(add_rc_deps _target_rc)
    set_source_files_properties(${_target_rc} PROPERTIES OBJECT_DEPENDS "${ARGN}")
endfunction()

# Make a resource depend on a target's output file (embedded with TESTDLL,
# RCDATA, ...). OBJECT_DEPENDS does not evaluate generator expressions, and a
# multi-config generator puts the target in a per-config subdirectory, so copy
# the output to a stable name in this directory and depend on the copy. For
# single-config builds the target itself already produces that file.
function(add_rc_target_dep _target_rc _target _filename)
    if(CMAKE_CONFIGURATION_TYPES)
        add_custom_command(
            OUTPUT ${CMAKE_CURRENT_BINARY_DIR}/${_filename}
            COMMAND ${CMAKE_COMMAND} -E copy_if_different
                    $<TARGET_FILE:${_target}> ${CMAKE_CURRENT_BINARY_DIR}/${_filename}
            DEPENDS ${_target})
    endif()
    set_property(SOURCE ${_target_rc} APPEND PROPERTY OBJECT_DEPENDS
                 ${CMAKE_CURRENT_BINARY_DIR}/${_filename})
endfunction()

add_custom_target(rostests_install COMMAND ${CMAKE_COMMAND} -DCOMPONENT=rostests -P ${CMAKE_BINARY_DIR}/cmake_install.cmake)
function(add_rostests_file)
    cmake_parse_arguments(_ROSTESTS "" "RENAME;SUBDIR;TARGET" "FILE" ${ARGN})
    if(NOT (_ROSTESTS_TARGET OR _ROSTESTS_FILE))
        message(FATAL_ERROR "You must provide a target or a file to install!")
    endif()

    set(_ROSTESTS_NAME_ON_CD "${_ROSTESTS_RENAME}")
    if(NOT _ROSTESTS_FILE)
        set(_ROSTESTS_FILE "$<TARGET_FILE:${_ROSTESTS_TARGET}>")
        if(NOT _ROSTESTS_RENAME)
            set(_ROSTESTS_NAME_ON_CD "$<TARGET_FILE_NAME:${_ROSTESTS_TARGET}>")
        endif()
    else()
        if(NOT _ROSTESTS_RENAME)
            get_filename_component(_ROSTESTS_NAME_ON_CD ${_ROSTESTS_FILE} NAME)
        endif()
    endif()

    if(_ROSTESTS_SUBDIR)
        set(_ROSTESTS_SUBDIR "/${_ROSTESTS_SUBDIR}")
    endif()

    if(_ROSTESTS_TARGET)
        add_cd_file(TARGET ${_ROSTESTS_TARGET} FILE ${_ROSTESTS_FILE} DESTINATION "reactos/bin${_ROSTESTS_SUBDIR}" NAME_ON_CD ${_ROSTESTS_NAME_ON_CD} FOR all)
    else()
        add_cd_file(FILE ${_ROSTESTS_FILE} DESTINATION "reactos/bin${_ROSTESTS_SUBDIR}" NAME_ON_CD ${_ROSTESTS_NAME_ON_CD} FOR all)
    endif()

    if(DEFINED ENV{ROSTESTS_INSTALL})
        if(_ROSTESTS_RENAME)
            install(FILES ${_ROSTESTS_FILE} DESTINATION "$ENV{ROSTESTS_INSTALL}${_ROSTESTS_SUBDIR}" COMPONENT rostests RENAME ${_ROSTESTS_RENAME})
        else()
            install(FILES ${_ROSTESTS_FILE} DESTINATION "$ENV{ROSTESTS_INSTALL}${_ROSTESTS_SUBDIR}" COMPONENT rostests)
        endif()
    endif()
endfunction()

if(PCH)
    macro(add_pch _target _pch _skip_list)
        target_precompile_headers(${_target} PRIVATE ${_pch})
        set_source_files_properties(${_skip_list} PROPERTIES SKIP_PRECOMPILE_HEADERS ON)
    endmacro()
else()
    macro(add_pch _target _pch _skip_list)
    endmacro()
endif()

function(set_target_cpp_properties _target)
    cmake_parse_arguments(_CPP "WITH_EXCEPTIONS;WITH_RTTI" "" "" ${ARGN})

    if (_CPP_WITH_EXCEPTIONS)
        set_target_properties(${_target} PROPERTIES WITH_CXX_EXCEPTIONS TRUE)
    endif()

    if (_CPP_WITH_RTTI)
        set_target_properties(${_target} PROPERTIES WITH_CXX_RTTI TRUE)
    endif()
endfunction()
