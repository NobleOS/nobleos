/*
 * FILE:            hal/halx86/apic/apictrap.S
 * COPYRIGHT:       See COPYING in the top level directory
 * PURPOSE:         System Traps, Entrypoints and Exitpoints
 * PROGRAMMER:      Timo Kreuzer (timo.kreuzer@reactos.org)
 */

/* INCLUDES ******************************************************************/

#include <asm.inc>

#include <ksamd64.inc>
#include <trapamd64.inc>
.code

TRAP_ENTRY HalpClockInterrupt, TF_SEND_EOI
TRAP_ENTRY HalpClockIpi, TF_SEND_EOI
TRAP_ENTRY HalpProfileInterrupt, TF_SEND_EOI

PUBLIC ApicSpuriousService
ApicSpuriousService:
    iretq

/* Rearm the error status register, then end the interrupt */
PUBLIC ApicErrorService
ApicErrorService:
    mov dword ptr [APIC_ESR], 0
    mov dword ptr [APIC_EOI], 0
    iretq

END
