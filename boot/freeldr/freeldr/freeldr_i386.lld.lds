/*
 * PROJECT:     FreeLoader
 * LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
 * PURPOSE:     lld-link linker script for PE freeldr (sections layout and BSS markers)
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 */

#if defined(__LINKER__)
/* lld-link rejects /LAST:.data; .data and merged .bss already trail .text/.rdata/.pdata. */
#elif !defined(__ASM__)

#pragma comment(linker, "/SECTION:.text,ERW /SECTION:.data,RW /MERGE:.MBDATA=.text /MERGE:INIT=.text /MERGE:.edata=.rdata")

#else

#include <asm.inc>

.section .data$ZZZ,"drw"
PUBLIC __bss_start__
__bss_start__:

.section .bss$ZZZ,"bw"
PUBLIC __bss_end__
__bss_end__:

#endif
