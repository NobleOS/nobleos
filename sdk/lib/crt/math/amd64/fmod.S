/*
 * COPYRIGHT:         See COPYING in the top level directory
 * PROJECT:           ReactOS system libraries
 * PURPOSE:           Implementation of fmod
 * FILE:              lib/sdk/crt/math/amd64/fmod.S
 * PROGRAMMER:        Timo Kreuzer (timo.kreuzer@reactos.org)
 */

/* INCLUDES ******************************************************************/

#include <asm.inc>

/* CODE **********************************************************************/
.code64

PUBLIC fmod
fmod:
    /* Leaf function: use the caller's home space, so rsp never moves and
       no unwind data is needed. Save the parameters. */
    movsd qword ptr [rsp + 16], xmm1     /* y */
    movsd qword ptr [rsp + 24], xmm0    /* x */

    /* Load x on top of y: st(0) = x, st(1) = y */
    fld qword ptr [rsp + 16]
    fld qword ptr [rsp + 24]

    /* fprem may return a partial remainder, so repeat while C2 is set */
.Lrepeat:
    fprem
    fstsw ax
    sahf
    jp .Lrepeat

    /* Drop the divisor and store the result */
    fstp st(1)
    fstp qword ptr [rsp + 8]
    movsd xmm0, qword ptr [rsp + 8]

    ret

END
