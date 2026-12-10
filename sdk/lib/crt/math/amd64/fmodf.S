/*
 * COPYRIGHT:         See COPYING in the top level directory
 * PROJECT:           ReactOS system libraries
 * PURPOSE:           Implementation of fmodf
 * FILE:              lib/sdk/crt/math/amd64/fmodf.S
 * PROGRAMMER:        Timo Kreuzer (timo.kreuzer@reactos.org)
 */

/* INCLUDES ******************************************************************/

#include <asm.inc>

/* CODE **********************************************************************/
.code64

PUBLIC fmodf
fmodf:
    /* Leaf function: use the caller's home space, so rsp never moves and
       no unwind data is needed. Save the parameters. */
    movss dword ptr [rsp + 16], xmm1     /* y */
    movss dword ptr [rsp + 24], xmm0    /* x */

    /* Load x on top of y: st(0) = x, st(1) = y */
    fld dword ptr [rsp + 16]
    fld dword ptr [rsp + 24]

    /* fprem may return a partial remainder, so repeat while C2 is set */
.Lrepeat:
    fprem
    fstsw ax
    sahf
    jp .Lrepeat

    /* Drop the divisor and store the result */
    fstp st(1)
    fstp dword ptr [rsp + 8]
    movss xmm0, dword ptr [rsp + 8]

    ret

END
