/*
 * PROJECT:     ReactOS TimeZone Utilities Library
 * LICENSE:     LGPL-2.1-or-later (https://spdx.org/licenses/LGPL-2.1-or-later)
 * PURPOSE:     Provides time-zone utility wrappers around Win32 functions,
 *              that are used by different ReactOS modules such as
 *              timedate.cpl, syssetup.dll.
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 */

#include <stdlib.h>
#include <windef.h>
#include <winbase.h>
#include <winreg.h>

#include "tzlib.h"

/* Registry locations used by the Windows time-zone model */
#define TIMEZONES_KEY_PATH      L"SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Time Zones"
#define TIMEZONE_INFO_KEY_PATH  L"SYSTEM\\CurrentControlSet\\Control\\TimeZoneInformation"

/* Value names inside a time-zone subkey */
#define VALUE_DISPLAY       L"Display"
#define VALUE_STANDARD      L"Std"
#define VALUE_DAYLIGHT      L"Dlt"
#define VALUE_TZI           L"TZI"
#define VALUE_INDEX         L"Index"

/* Value names inside the current time-zone information key */
#define VALUE_TIMEZONE_KEY  L"TimeZoneKeyName"
#define VALUE_STANDARD_NAME L"StandardName"
#define VALUE_DISABLE_AUTO  L"DisableAutoDaylightTimeSet"

#define MAX_ZONE_NAME_LENGTH 256

/* HELPERS ******************************************************************/

static
LONG
QueryStringValue(IN HKEY Key,
                 IN LPCWSTR ValueName,
                 OUT PWCHAR Buffer OPTIONAL,
                 IN OUT PULONG BufferSize OPTIONAL)
{
    LONG Error;
    DWORD Type = 0;
    DWORD Size;

    /* Nothing to do when the caller does not want the value */
    if (Buffer == NULL || BufferSize == NULL)
        return ERROR_SUCCESS;

    Size = *BufferSize;
    Error = RegQueryValueExW(Key,
                             ValueName,
                             NULL,
                             &Type,
                             (LPBYTE)Buffer,
                             &Size);
    if (Error != ERROR_SUCCESS)
        return Error;

    /* The time-zone names are stored as plain strings */
    if (Type != REG_SZ && Type != REG_EXPAND_SZ)
        return ERROR_INVALID_DATA;

    *BufferSize = Size;
    return ERROR_SUCCESS;
}

static
LONG
QueryDwordValue(IN HKEY Key,
                IN LPCWSTR ValueName,
                OUT PULONG Value)
{
    LONG Error;
    DWORD Type = 0;
    DWORD Size = sizeof(ULONG);
    ULONG Data = 0;

    Error = RegQueryValueExW(Key,
                             ValueName,
                             NULL,
                             &Type,
                             (LPBYTE)&Data,
                             &Size);
    if (Error != ERROR_SUCCESS)
        return Error;

    if (Type != REG_DWORD || Size != sizeof(ULONG))
        return ERROR_INVALID_DATA;

    *Value = Data;
    return ERROR_SUCCESS;
}

/* FUNCTIONS ****************************************************************/

BOOL
GetTimeZoneListIndex(IN OUT PULONG pIndex)
{
    HKEY InfoKey = NULL;
    HKEY ZonesKey = NULL;
    HKEY ZoneKey = NULL;
    WCHAR ZoneName[MAX_ZONE_NAME_LENGTH];
    DWORD Type = 0;
    DWORD Size;
    LONG Error;
    BOOL Success = FALSE;

    if (pIndex == NULL)
        return FALSE;

    /* Read the key name of the currently selected time zone */
    Error = RegOpenKeyExW(HKEY_LOCAL_MACHINE,
                          TIMEZONE_INFO_KEY_PATH,
                          0,
                          KEY_QUERY_VALUE,
                          &InfoKey);
    if (Error != ERROR_SUCCESS)
        goto done;

    Size = sizeof(ZoneName);
    Error = RegQueryValueExW(InfoKey,
                             VALUE_TIMEZONE_KEY,
                             NULL,
                             &Type,
                             (LPBYTE)ZoneName,
                             &Size);
    if (Error != ERROR_SUCCESS || Type != REG_SZ)
    {
        /* Older systems only store the standard name */
        Size = sizeof(ZoneName);
        Error = RegQueryValueExW(InfoKey,
                                 VALUE_STANDARD_NAME,
                                 NULL,
                                 &Type,
                                 (LPBYTE)ZoneName,
                                 &Size);
        if (Error != ERROR_SUCCESS || Type != REG_SZ)
            goto done;
    }

    /* RegQueryValueExW does not guarantee termination for a full buffer */
    ZoneName[(sizeof(ZoneName) / sizeof(WCHAR)) - 1] = L'\0';

    /* Look up the index of that zone in the time-zone list */
    Error = RegOpenKeyExW(HKEY_LOCAL_MACHINE,
                          TIMEZONES_KEY_PATH,
                          0,
                          KEY_QUERY_VALUE,
                          &ZonesKey);
    if (Error != ERROR_SUCCESS)
        goto done;

    Error = RegOpenKeyExW(ZonesKey,
                          ZoneName,
                          0,
                          KEY_QUERY_VALUE,
                          &ZoneKey);
    if (Error != ERROR_SUCCESS)
        goto done;

    Error = QueryDwordValue(ZoneKey, VALUE_INDEX, pIndex);
    if (Error == ERROR_SUCCESS)
        Success = TRUE;

done:
    if (ZoneKey != NULL)
        RegCloseKey(ZoneKey);
    if (ZonesKey != NULL)
        RegCloseKey(ZonesKey);
    if (InfoKey != NULL)
        RegCloseKey(InfoKey);

    return Success;
}

LONG
QueryTimeZoneData(IN HKEY hZoneKey,
                  OUT PULONG Index OPTIONAL,
                  OUT PREG_TZI_FORMAT TimeZoneInfo,
                  OUT PWCHAR Description OPTIONAL,
                  IN OUT PULONG DescriptionSize OPTIONAL,
                  OUT PWCHAR StandardName OPTIONAL,
                  IN OUT PULONG StandardNameSize OPTIONAL,
                  OUT PWCHAR DaylightName OPTIONAL,
                  IN OUT PULONG DaylightNameSize OPTIONAL)
{
    LONG Error;
    DWORD Type = 0;
    DWORD Size;

    if (hZoneKey == NULL || TimeZoneInfo == NULL)
        return ERROR_INVALID_PARAMETER;

    /* The binary TZI value has exactly the REG_TZI_FORMAT layout */
    Size = sizeof(REG_TZI_FORMAT);
    Error = RegQueryValueExW(hZoneKey,
                             VALUE_TZI,
                             NULL,
                             &Type,
                             (LPBYTE)TimeZoneInfo,
                             &Size);
    if (Error != ERROR_SUCCESS)
        return Error;

    if (Type != REG_BINARY || Size != sizeof(REG_TZI_FORMAT))
        return ERROR_INVALID_DATA;

    /* Optional enumeration index */
    if (Index != NULL)
    {
        Error = QueryDwordValue(hZoneKey, VALUE_INDEX, Index);
        if (Error != ERROR_SUCCESS)
            return Error;
    }

    /* Localized display name */
    Error = QueryStringValue(hZoneKey,
                             VALUE_DISPLAY,
                             Description,
                             DescriptionSize);
    if (Error != ERROR_SUCCESS)
        return Error;

    /* Standard-time and daylight-time names */
    Error = QueryStringValue(hZoneKey,
                             VALUE_STANDARD,
                             StandardName,
                             StandardNameSize);
    if (Error != ERROR_SUCCESS)
        return Error;

    Error = QueryStringValue(hZoneKey,
                             VALUE_DAYLIGHT,
                             DaylightName,
                             DaylightNameSize);
    if (Error != ERROR_SUCCESS)
        return Error;

    return ERROR_SUCCESS;
}

VOID
EnumerateTimeZoneList(IN PENUM_TIMEZONE_CALLBACK Callback,
                      IN PVOID Context OPTIONAL)
{
    HKEY ZonesKey;
    WCHAR ZoneName[MAX_ZONE_NAME_LENGTH];
    DWORD Index;
    DWORD NameLength;
    LONG Error;

    if (Callback == NULL)
        return;

    Error = RegOpenKeyExW(HKEY_LOCAL_MACHINE,
                          TIMEZONES_KEY_PATH,
                          0,
                          KEY_ENUMERATE_SUB_KEYS,
                          &ZonesKey);
    if (Error != ERROR_SUCCESS)
        return;

    /* Each subkey describes one time zone; pass an open handle to the caller */
    for (Index = 0; ; Index++)
    {
        HKEY ZoneKey;
        LONG Result;

        NameLength = sizeof(ZoneName);
        Error = RegEnumKeyExW(ZonesKey,
                              Index,
                              ZoneName,
                              &NameLength,
                              NULL,
                              NULL,
                              NULL,
                              NULL);
        if (Error != ERROR_SUCCESS)
            break;

        Error = RegOpenKeyExW(ZonesKey,
                              ZoneName,
                              0,
                              KEY_QUERY_VALUE,
                              &ZoneKey);
        if (Error != ERROR_SUCCESS)
            continue;

        Result = Callback(ZoneKey, Context);
        RegCloseKey(ZoneKey);

        /* Stop on a real failure, as the callback could not store the entry */
        if (Result != ERROR_SUCCESS)
            break;
    }

    RegCloseKey(ZonesKey);
}

BOOL
GetAutoDaylight(VOID)
{
    HKEY Key;
    DWORD Type = 0;
    DWORD Size = sizeof(ULONG);
    ULONG Disable = 0;
    LONG Error;

    Error = RegOpenKeyExW(HKEY_LOCAL_MACHINE,
                          TIMEZONE_INFO_KEY_PATH,
                          0,
                          KEY_QUERY_VALUE,
                          &Key);
    if (Error != ERROR_SUCCESS)
        return TRUE;

    Error = RegQueryValueExW(Key,
                             VALUE_DISABLE_AUTO,
                             NULL,
                             &Type,
                             (LPBYTE)&Disable,
                             &Size);
    RegCloseKey(Key);

    /* Automatic daylight saving is enabled unless the flag is set */
    if (Error == ERROR_SUCCESS && Type == REG_DWORD && Disable != 0)
        return FALSE;

    return TRUE;
}

VOID
SetAutoDaylight(IN BOOL EnableAutoDaylightTime)
{
    HKEY Key;
    LONG Error;

    Error = RegCreateKeyExW(HKEY_LOCAL_MACHINE,
                            TIMEZONE_INFO_KEY_PATH,
                            0,
                            NULL,
                            REG_OPTION_NON_VOLATILE,
                            KEY_SET_VALUE,
                            NULL,
                            &Key,
                            NULL);
    if (Error != ERROR_SUCCESS)
        return;

    if (EnableAutoDaylightTime)
    {
        /* Absence of the value means automatic daylight saving is enabled */
        RegDeleteValueW(Key, VALUE_DISABLE_AUTO);
    }
    else
    {
        ULONG Disable = 1;
        RegSetValueExW(Key,
                       VALUE_DISABLE_AUTO,
                       0,
                       REG_DWORD,
                       (const BYTE *)&Disable,
                       sizeof(Disable));
    }

    RegCloseKey(Key);
}

/* EOF */
