
add_subdirectory(shlwapi_resource_dll)

list(APPEND SOURCE
    AssocQueryKey.c
    AssocQueryString.c
    CharUpperNoDBCS.cpp
    IShellFolderHelpers.cpp
    IsOS.c
    IsQSForward.cpp
    IStreamPidl.cpp
    MapWin32ErrorToSTG.c
    NextPath.c
    PathFileExistsDefExtAndAttributesW.c
    PathFindOnPath.c
    PathIsUNC.c
    PathIsUNCServer.c
    PathIsUNCServerShare.c
    PathUnExpandEnvStrings.c
    PathUnExpandEnvStringsForUser.c
    QuerySourceCreateFromKey.cpp
    SHAreIconsEqual.c
    SHGetFileDescription.c
    SHGetRestriction.c
    SHInvokeCommandsOnContextMenu.cpp
    SHLoadIndirectString.c
    SHLoadRegUIString.c
    SHPropertyBag.cpp
    StrDup.c
    StrFormatByteSizeW.c
    StrToInt.c
    testdata.rc
    testlist.c)

add_executable(shlwapi_apitest ${SOURCE})
add_rc_target_dep(testdata.rc shlwapi_resource_dll shlwapi_resource_dll.dll)
set_module_type(shlwapi_apitest win32cui)
target_link_libraries(shlwapi_apitest ${PSEH_LIB} uuid)
add_importlibs(shlwapi_apitest shlwapi oleaut32 ole32 user32 gdi32 advapi32 msvcrt kernel32)
add_dependencies(shlwapi_apitest shlwapi_resource_dll)
add_rostests_file(TARGET shlwapi_apitest)
