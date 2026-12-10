
#include <asm.inc>
#include "tsc.h"

.code


EXTERN TscCalibrationPhase:BYTE
EXTERN TscCalibrationArray:DWORD
EXTERN HalpSendEOI:PROC

PUBLIC TscCalibrationISR
FUNC TscCalibrationISR
    push rax
    push rbx
    push rcx
    push rdx
    .ENDPROLOG

    /* The first thing we do is read the current TSC value */
    rdtsc

    /* Read the current phase */
    movzx rcx, byte ptr [rip+TscCalibrationPhase]

    /* Check if we're already done */
    cmp cl, NUM_SAMPLES
    jnb CalibrationISR_Exit

    /* Store the current value */
    shl rcx, 3
    lea rbx, [rip+TscCalibrationArray]
    mov dword ptr [rbx + rcx], eax
    mov dword ptr [rbx + rcx + 4], edx

    /* Advance phase */
    inc byte ptr [rip+TscCalibrationPhase]

CalibrationISR_Exit:
    /* Read CMOS register C */
    mov al, HEX(0C)
    out HEX(70), al
#ifdef _USE_ML
    jmp $+2
    in al, HEX(71)
    jmp $+2
#else
    jmp 1f
1:
    in al, HEX(71)
    jmp 1f
1:
#endif

    /* Send EOI */
    call HalpSendEOI

    pop rdx
    pop rcx
    pop rbx
    pop rax
    iretq
ENDFUNC

END
