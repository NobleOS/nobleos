/*
 * PROJECT:     NobleOS api tests
 * LICENSE:     LGPL-2.1-or-later (https://spdx.org/licenses/LGPL-2.1-or-later)
 * PURPOSE:     Tests for the operating system version reported to applications
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 */

#include "precomp.h"
#include <versionhelpers.h>

#define REAL_MAJOR      10
#define REAL_MINOR      0
#define REAL_BUILD      19045
#define COMPAT_MAJOR    6
#define COMPAT_MINOR    2
#define COMPAT_BUILD    9200

static void
CheckRegistryString(HKEY Key, const WCHAR *Name, const WCHAR *Expected)
{
    WCHAR Buffer[128] = { 0 };
    DWORD Size = sizeof(Buffer);
    DWORD Type = 0;
    LONG Result;

    Result = RegQueryValueExW(Key, Name, NULL, &Type, (LPBYTE)Buffer, &Size);
    ok_eq_long(Result, ERROR_SUCCESS);
    ok_eq_ulong(Type, REG_SZ);
    ok(!wcscmp(Buffer, Expected), "%S = '%S', expected '%S'\n",
       Name, Buffer, Expected);
}

static void
TestRegistry(VOID)
{
    HKEY Key;
    DWORD Value, Size, Type;
    LONG Result;

    Result = RegOpenKeyExW(HKEY_LOCAL_MACHINE,
                           L"SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion",
                           0, KEY_QUERY_VALUE, &Key);
    ok_eq_long(Result, ERROR_SUCCESS);
    if (Result != ERROR_SUCCESS)
        return;

    /* Windows 10 keeps its NT version 6.3 in this value */
    CheckRegistryString(Key, L"CurrentVersion", L"6.3");
    CheckRegistryString(Key, L"CurrentBuild", L"19045");
    CheckRegistryString(Key, L"CurrentBuildNumber", L"19045");

    Size = sizeof(Value);
    Type = 0;
    Result = RegQueryValueExW(Key, L"CurrentMajorVersionNumber", NULL, &Type,
                              (LPBYTE)&Value, &Size);
    ok_eq_long(Result, ERROR_SUCCESS);
    ok_eq_ulong(Type, REG_DWORD);
    ok_eq_ulong(Value, REAL_MAJOR);

    Size = sizeof(Value);
    Type = 0;
    Result = RegQueryValueExW(Key, L"CurrentMinorVersionNumber", NULL, &Type,
                              (LPBYTE)&Value, &Size);
    ok_eq_long(Result, ERROR_SUCCESS);
    ok_eq_ulong(Type, REG_DWORD);
    ok_eq_ulong(Value, REAL_MINOR);

    RegCloseKey(Key);
}

static BOOL
CheckReportedVersion(DWORD Major,
                     DWORD Minor,
                     DWORD Build)
{
    OSVERSIONINFOEXW Version;
    DWORDLONG ConditionMask = 0;

    ZeroMemory(&Version, sizeof(Version));
    Version.dwOSVersionInfoSize = sizeof(Version);
    Version.dwMajorVersion = Major;
    Version.dwMinorVersion = Minor;
    Version.dwBuildNumber = Build;

    ConditionMask = VerSetConditionMask(ConditionMask, VER_MAJORVERSION, VER_EQUAL);
    ConditionMask = VerSetConditionMask(ConditionMask, VER_MINORVERSION, VER_EQUAL);
    ConditionMask = VerSetConditionMask(ConditionMask, VER_BUILDNUMBER, VER_EQUAL);

    return VerifyVersionInfoW(&Version,
                              VER_MAJORVERSION | VER_MINORVERSION | VER_BUILDNUMBER,
                              ConditionMask);
}

START_TEST(Version)
{
    RTL_OSVERSIONINFOEXW RtlVersion;
    OSVERSIONINFOEXW VersionExW;
    OSVERSIONINFOA VersionExA;
    WCHAR Path[MAX_PATH];
    WCHAR *FileName;
    STARTUPINFOW StartupInfo;
    PROCESS_INFORMATION ProcessInfo;
    DWORD ExitCode;
    DWORD Length;
    BOOL Ret;

    ok(0, "Deliberate failure: checks that the regression gate blocks a pull request\n");

    /* RtlGetVersion always reports the real version of the system */
    ZeroMemory(&RtlVersion, sizeof(RtlVersion));
    RtlVersion.dwOSVersionInfoSize = sizeof(RtlVersion);
    ok_eq_long(RtlGetVersion((PRTL_OSVERSIONINFOW)&RtlVersion), STATUS_SUCCESS);
    ok_eq_ulong(RtlVersion.dwMajorVersion, REAL_MAJOR);
    ok_eq_ulong(RtlVersion.dwMinorVersion, REAL_MINOR);
    ok_eq_ulong(RtlVersion.dwBuildNumber, REAL_BUILD);
    ok_eq_ulong(RtlVersion.dwPlatformId, VER_PLATFORM_WIN32_NT);
    ok(!wcscmp(RtlVersion.szCSDVersion, L""), "szCSDVersion = '%S', expected empty\n",
       RtlVersion.szCSDVersion);
    ok_eq_ulong(RtlVersion.wServicePackMajor, 0);
    ok_eq_ulong(RtlVersion.wServicePackMinor, 0);

    /* This test binary has no manifest, so the compatibility-aware APIs
     * report Windows 8. */
    ZeroMemory(&VersionExW, sizeof(VersionExW));
    VersionExW.dwOSVersionInfoSize = sizeof(VersionExW);
    Ret = GetVersionExW((LPOSVERSIONINFOW)&VersionExW);
    ok(Ret, "GetVersionExW failed\n");
    ok_eq_ulong(VersionExW.dwMajorVersion, COMPAT_MAJOR);
    ok_eq_ulong(VersionExW.dwMinorVersion, COMPAT_MINOR);
    ok_eq_ulong(VersionExW.dwBuildNumber, COMPAT_BUILD);
    ok_eq_ulong(VersionExW.dwPlatformId, VER_PLATFORM_WIN32_NT);
    ok(!wcscmp(VersionExW.szCSDVersion, L""), "szCSDVersion = '%S', expected empty\n",
       VersionExW.szCSDVersion);
    ok_eq_ulong(VersionExW.wServicePackMajor, 0);
    ok_eq_ulong(VersionExW.wServicePackMinor, 0);

    ZeroMemory(&VersionExA, sizeof(VersionExA));
    VersionExA.dwOSVersionInfoSize = sizeof(VersionExA);
    Ret = GetVersionExA(&VersionExA);
    ok(Ret, "GetVersionExA failed\n");
    ok_eq_ulong(VersionExA.dwMajorVersion, COMPAT_MAJOR);
    ok_eq_ulong(VersionExA.dwMinorVersion, COMPAT_MINOR);
    ok_eq_ulong(VersionExA.dwBuildNumber, COMPAT_BUILD);
    ok_eq_str(VersionExA.szCSDVersion, "");

    ok_eq_ulong(GetVersion(),
                MAKELONG(MAKEWORD(COMPAT_MAJOR, COMPAT_MINOR), COMPAT_BUILD));

    /* VerifyVersionInfo agrees with GetVersionEx */
    ok(CheckReportedVersion(COMPAT_MAJOR, COMPAT_MINOR, COMPAT_BUILD),
       "VerifyVersionInfo rejected the reported version\n");
    ok(!CheckReportedVersion(REAL_MAJOR, REAL_MINOR, REAL_BUILD),
       "VerifyVersionInfo accepted the real version in an unmanifested process\n");
    ok_eq_long(GetLastError(), ERROR_OLD_WIN_VERSION);

    ok_eq_long(IsWindows8OrGreater(), TRUE);
    ok_eq_long(IsWindows10OrGreater(), FALSE);

    /* The registry carries the Windows 10 version values */
    TestRegistry();

    /* Run the same checks in a binary whose manifest declares Windows 10 */
    Length = GetModuleFileNameW(NULL, Path, ARRAYSIZE(Path));
    ok(Length != 0 && Length < ARRAYSIZE(Path), "GetModuleFileNameW failed\n");
    if (Length == 0 || Length >= ARRAYSIZE(Path))
        return;

    FileName = wcsrchr(Path, L'\\');
    if (FileName)
        FileName++;
    else
        FileName = Path;
    if ((FileName - Path) + ARRAYSIZE(L"testdata\\version_manifest.exe") > ARRAYSIZE(Path))
    {
        skip("Test path is too long\n");
        return;
    }
    wcscpy(FileName, L"testdata\\version_manifest.exe");

    ZeroMemory(&StartupInfo, sizeof(StartupInfo));
    StartupInfo.cb = sizeof(StartupInfo);
    ZeroMemory(&ProcessInfo, sizeof(ProcessInfo));

    Ret = CreateProcessW(Path, NULL, NULL, NULL, FALSE, 0, NULL, NULL,
                         &StartupInfo, &ProcessInfo);
    ok(Ret, "Failed to start the manifested test binary '%S'\n", Path);
    if (!Ret)
        return;

    WaitForSingleObject(ProcessInfo.hProcess, INFINITE);
    ExitCode = 0xdeadbeef;
    Ret = GetExitCodeProcess(ProcessInfo.hProcess, &ExitCode);
    ok(Ret, "GetExitCodeProcess failed\n");
    ok_eq_ulong(ExitCode, 0);

    CloseHandle(ProcessInfo.hThread);
    CloseHandle(ProcessInfo.hProcess);
}
