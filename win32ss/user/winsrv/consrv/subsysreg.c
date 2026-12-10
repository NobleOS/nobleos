/*
 * COPYRIGHT:       See COPYING in the top level directory
 * PROJECT:         ReactOS Console Server DLL
 * FILE:            win32ss/user/winsrv/consrv/subsysreg.c
 * PURPOSE:         Registration APIs for VDM, OS2 and IME subsystems
 * PROGRAMMERS:     Hermes Belusca-Maito (hermes.belusca@sfr.fr)
 */

/* INCLUDES *******************************************************************/

#include "consrv.h"

#define NDEBUG
#include <debug.h>

/* PUBLIC SERVER APIS *********************************************************/

/*
 * VDM Subsystem
 */

/* API_NUMBER: ConsolepRegisterVDM */
CON_API(SrvRegisterConsoleVDM,
        CONSOLE_REGISTERVDM, RegisterVDMRequest)
{
    UNREFERENCED_PARAMETER(ProcessData);
    UNREFERENCED_PARAMETER(Console);
    UNREFERENCED_PARAMETER(ApiMessage);
    UNREFERENCED_PARAMETER(RegisterVDMRequest);
    UNREFERENCED_PARAMETER(ReplyCode);

    DPRINT1("%s not supported\n", __FUNCTION__);
    return STATUS_NOT_SUPPORTED;
}

/* API_NUMBER: ConsolepVDMOperation */
CSR_API(SrvVDMConsoleOperation)
{
    DPRINT1("%s not supported\n", __FUNCTION__);
    return STATUS_NOT_SUPPORTED;
}


/*
 * OS/2 Subsystem
 */

/* API_NUMBER: ConsolepRegisterOS2 */
CSR_API(SrvRegisterConsoleOS2)
{
    DPRINT1("%s not yet implemented\n", __FUNCTION__);
    return STATUS_NOT_IMPLEMENTED;
}

/* API_NUMBER: ConsolepSetOS2OemFormat */
CSR_API(SrvSetConsoleOS2OemFormat)
{
    DPRINT1("%s not yet implemented\n", __FUNCTION__);
    return STATUS_NOT_IMPLEMENTED;
}


/*
 * IME Subsystem
 */

/* API_NUMBER: ConsolepRegisterConsoleIME */
CSR_API(SrvRegisterConsoleIME)
{
    DPRINT1("%s not yet implemented\n", __FUNCTION__);
    return STATUS_NOT_IMPLEMENTED;
}

/* API_NUMBER: ConsolepUnregisterConsoleIME */
CSR_API(SrvUnregisterConsoleIME)
{
    DPRINT1("%s not yet implemented\n", __FUNCTION__);
    return STATUS_NOT_IMPLEMENTED;
}

/* EOF */
