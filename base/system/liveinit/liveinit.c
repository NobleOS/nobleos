/*
 * PROJECT:     NobleOS live system initialisation
 * LICENSE:     GPL-3.0-or-later (https://spdx.org/licenses/GPL-3.0-or-later)
 * PURPOSE:     Runs the registrations the live system needs at boot and
 *              starts the logon user process.
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 *
 * The live image boots from read-only media with volatile registry hives, so
 * it cannot keep the registrations that setup makes on an installed system.
 * Everything that is the same on every boot lives in the live hives; this
 * program runs the DLL registrations and type library registrations that
 * cannot be produced at build time.  The lists stay in the syssetup.inf
 * sections that setup used, read through setupapi, so they are maintained in
 * one place.  It does not depend on syssetup.dll.
 *
 * Winlogon starts it through SYSTEM\Setup\CmdLine while the live registry is
 * still in setup mode; it then starts userinit.exe, which starts the shell.
 */

/* INCLUDES *****************************************************************/

#include <stdarg.h>

#define WIN32_NO_STATUS
#define _INC_WINDOWS
#include <windef.h>
#include <winbase.h>
#include <winreg.h>
#include <wingdi.h>
#include <winuser.h>
#include <setupapi.h>
#include <objbase.h>
#include <rpcproxy.h>
#include <pseh/pseh2.h>

#define NDEBUG
#include <debug.h>

/* The user-mode PlugPlay manager creates this event once it is running, and
 * signals it when it has no device installations left to process. */
#define PNP_MANAGER_EVENT   L"Global\\PnP_No_Pending_Install_Events"
#define PNP_MANAGER_WAIT_MS 60000
#define PNP_INSTALL_WAIT_MS 120000

/* FUNCTIONS ****************************************************************/

static VOID
RegisterInfSection(
    _In_ HINF hInf,
    _In_ PCWSTR Section,
    _In_ UINT Flags)
{
    _SEH2_TRY
    {
        if (!SetupInstallFromInfSectionW(NULL,
                                         hInf,
                                         Section,
                                         Flags,
                                         NULL,
                                         NULL,
                                         0,
                                         NULL,
                                         NULL,
                                         NULL,
                                         NULL))
        {
            DPRINT1("liveinit: section %S failed (error %lu)\n",
                    Section, GetLastError());
        }
    }
    _SEH2_EXCEPT(EXCEPTION_EXECUTE_HANDLER)
    {
        DPRINT1("liveinit: exception while running section %S\n", Section);
    }
    _SEH2_END;
}

/*
 * Runs the component install sections listed in [Infs.Always], the same way
 * syssetup's InstallSysSetupInfComponents did.  The only entry on the live
 * image is syssetup.inf,EarlyPhaseSetup, which registers comctl32, ole32 and
 * netcfgx before the rest of the COM registration.
 */
static VOID
RegisterInfsAlways(
    _In_ HINF hSysSetupInf)
{
    INFCONTEXT InfContext;
    WCHAR szName[MAX_PATH];
    WCHAR szSection[MAX_PATH];
    HINF hComponentInf;

    if (!SetupFindFirstLineW(hSysSetupInf, L"Infs.Always", NULL, &InfContext))
        return;

    do
    {
        if (!SetupGetStringFieldW(&InfContext, 1, szName, ARRAYSIZE(szName), NULL))
            continue;
        if (!SetupGetStringFieldW(&InfContext, 2, szSection, ARRAYSIZE(szSection), NULL))
            continue;

        hComponentInf = SetupOpenInfFileW(szName, NULL, INF_STYLE_WIN4, NULL);
        if (hComponentInf == INVALID_HANDLE_VALUE)
        {
            DPRINT1("liveinit: cannot open %S (error %lu)\n", szName, GetLastError());
            continue;
        }

        RegisterInfSection(hComponentInf, szSection, SPINST_ALL);
        SetupCloseInfFile(hComponentInf);
    }
    while (SetupFindNextLine(&InfContext, &InfContext));
}

/*
 * Waits until the user-mode PlugPlay manager has installed the devices it
 * found at boot.  The manager is started by the service controller; wait for
 * its event to exist first, then for the manager to report no pending
 * installation.  A timeout is not fatal: the shell still starts, and a boot
 * where devices did not install is visible in the log.
 */
static VOID
WaitForDeviceInstalls(VOID)
{
    HANDLE hEvent = NULL;
    DWORD dwWaited = 0;
    DWORD dwResult;

    while (dwWaited < PNP_MANAGER_WAIT_MS)
    {
        hEvent = OpenEventW(SYNCHRONIZE, FALSE, PNP_MANAGER_EVENT);
        if (hEvent != NULL)
            break;

        Sleep(100);
        dwWaited += 100;
    }

    if (hEvent == NULL)
    {
        DPRINT1("liveinit: PlugPlay did not start within %lu ms\n", PNP_MANAGER_WAIT_MS);
        return;
    }

    dwResult = WaitForSingleObject(hEvent, PNP_INSTALL_WAIT_MS);
    if (dwResult != WAIT_OBJECT_0)
    {
        DPRINT1("liveinit: device installation did not finish within %lu ms (status %lu)\n",
                PNP_INSTALL_WAIT_MS, dwResult);
    }

    CloseHandle(hEvent);
}

/*
 * Registers the type libraries named in [TypeLibraries] by loading each file
 * and registering its resource, the same way syssetup's RegisterTypeLibraries
 * did.  All entries are in the system directory.
 */
static VOID
RegisterTypeLibraries(
    _In_ HINF hSysSetupInf)
{
    INFCONTEXT InfContext;
    WCHAR szName[MAX_PATH];
    WCHAR szPath[MAX_PATH];
    HMODULE hModule;

    if (!SetupFindFirstLineW(hSysSetupInf, L"TypeLibraries", NULL, &InfContext))
        return;

    do
    {
        if (!SetupGetStringFieldW(&InfContext, 1, szName, ARRAYSIZE(szName), NULL))
            continue;

        if (GetSystemDirectoryW(szPath, ARRAYSIZE(szPath)) == 0)
            continue;
        if (szPath[wcslen(szPath) - 1] != L'\\')
            wcscat(szPath, L"\\");
        if (wcslen(szPath) + wcslen(szName) >= ARRAYSIZE(szPath))
            continue;
        wcscat(szPath, szName);

        hModule = LoadLibraryW(szPath);
        if (hModule == NULL)
        {
            DPRINT1("liveinit: cannot load %S (error %lu)\n", szPath, GetLastError());
            continue;
        }

        _SEH2_TRY
        {
            __wine_register_resources(hModule);
        }
        _SEH2_EXCEPT(EXCEPTION_EXECUTE_HANDLER)
        {
            DPRINT1("liveinit: exception while registering %S\n", szPath);
        }
        _SEH2_END;

        FreeLibrary(hModule);
    }
    while (SetupFindNextLine(&InfContext, &InfContext));
}

/*
 * Starts userinit.exe, which starts the shell.  setup's InstallLiveCD started
 * it in the same way after the registrations.
 */
static BOOL
StartUserinit(VOID)
{
    STARTUPINFOW StartupInfo;
    PROCESS_INFORMATION ProcessInformation;
    WCHAR CommandLine[] = L"userinit.exe";
    BOOL bResult;

    ZeroMemory(&StartupInfo, sizeof(StartupInfo));
    StartupInfo.cb = sizeof(StartupInfo);

    bResult = CreateProcessW(NULL,
                             CommandLine,
                             NULL,
                             NULL,
                             FALSE,
                             0,
                             NULL,
                             NULL,
                             &StartupInfo,
                             &ProcessInformation);
    if (!bResult)
    {
        DPRINT1("liveinit: cannot start userinit.exe (error %lu)\n", GetLastError());
        return FALSE;
    }

    CloseHandle(ProcessInformation.hThread);
    CloseHandle(ProcessInformation.hProcess);
    return TRUE;
}

/* ENTRY POINT **************************************************************/

int
wmain(
    int argc,
    WCHAR **argv)
{
    HINF hSysSetupInf;
    HRESULT hrCom;
    DWORD dwStart;
    DWORD dwRegistered;
    BOOL bUserinit;

    UNREFERENCED_PARAMETER(argc);
    UNREFERENCED_PARAMETER(argv);

    dwStart = GetTickCount();

    hrCom = CoInitialize(NULL);
    if (FAILED(hrCom))
        DPRINT1("liveinit: CoInitialize failed; COM-based registrations may fail\n");

    hSysSetupInf = SetupOpenInfFileW(L"syssetup.inf", NULL, INF_STYLE_WIN4, NULL);
    if (hSysSetupInf == INVALID_HANDLE_VALUE)
        DPRINT1("liveinit: cannot open syssetup.inf (error %lu)\n", GetLastError());

    if (hSysSetupInf != INVALID_HANDLE_VALUE)
        RegisterInfsAlways(hSysSetupInf);

    WaitForDeviceInstalls();

    if (hSysSetupInf != INVALID_HANDLE_VALUE)
    {
        /* The static part of RegistrationPhase2 (AddReg=Classes) is in the
         * live hive, so only the DLL registrations run here. */
        RegisterInfSection(hSysSetupInf, L"RegistrationPhase2", SPINST_REGSVR);
        RegisterTypeLibraries(hSysSetupInf);
        SetupCloseInfFile(hSysSetupInf);
    }

    if (SUCCEEDED(hrCom))
        CoUninitialize();

    dwRegistered = GetTickCount() - dwStart;
    bUserinit = StartUserinit();

    DPRINT1("liveinit: registrations took %lu ms, userinit %s\n",
            dwRegistered, bUserinit ? L"started" : L"failed");

    return bUserinit ? 0 : 1;
}

/* EOF */
