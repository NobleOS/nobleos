# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Install the fonts of the selected build profile
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
# core keeps the console and win32k minimum: Lucida Console (console), the
# Tahoma/Microsoft Sans Serif UI faces, Marlett glyphs, the fixed substitutes
# and the VGA OEM font win32k names. Everything else is desktop.

list(APPEND CORE_FONT_FILES
    arial.ttf
    arialbd.ttf
    arialbi.ttf
    ariali.ttf
    cour.ttf
    courbd.ttf
    courbi.ttf
    couri.ttf
    FSEX301-L2.ttf
    FreeSans.ttf
    lucon.ttf
    Marlett.ttf
    micross.ttf
    tahoma.ttf
    tahomabd.ttf
    times.ttf
    timesbd.ttf
    timesbi.ttf
    timesi.ttf
    # The console's default face is "VGA"; UniVGA16 is the only font in the
    # tree whose family name is VGA.
    UniVGA16.ttf)

list(APPEND DESKTOP_FONT_FILES
    ariblk.ttf
    comic.ttf
    comicbd.ttf
    framd.ttf
    framdit.ttf
    FreeSansBold.ttf
    FreeSansBoldOblique.ttf
    FreeSansOblique.ttf
    FSEX301.ttf
    georgia.ttf
    georgiab.ttf
    georgiai.ttf
    georgiaz.ttf
    pala.ttf
    palab.ttf
    palabi.ttf
    palai.ttf
    SourceSansPro-Regular.ttf
    SourceSansPro-Bold.ttf
    SourceSansPro-BoldIt.ttf
    SourceSansPro-It.ttf
    #ssee874.fon # to be added (CORE-16165 and CORE-16166)
    #ssee1255.fon # to be added (CORE-16165 and CORE-16166)
    #ssee1256.fon # to be added (CORE-16165 and CORE-16166)
    #ssee1257.fon # to be added (CORE-16165 and CORE-16166)
    #sserife.fon # to be added (CORE-16165 and CORE-16166)
    #sserifeg.fon # to be added (CORE-16165 and CORE-16166)
    #sserifer.fon # to be added (CORE-16165 and CORE-16166)
    #sserifet.fon # to be added (CORE-16165 and CORE-16166)
    symbol.ttf
    trebuc.ttf
    trebucbd.ttf
    trebucbi.ttf
    trebucit.ttf
    verdanab.ttf
    verdanaz.ttf
    verdanai.ttf
    verdana.ttf
    wingding.ttf)

if(NOBLEOS_PROFILE STREQUAL "core")
    # vgafix.fon/vgasys.fon are named by win32k's GRE font entries but do not
    # exist in the tree, and vgaoem.fon is excluded from installation because
    # of CORE-17327. Shipping it here makes the console font search assert on
    # its OEM charset (debug builds), so core installs neither either.
    set(FONT_FILES ${CORE_FONT_FILES})
else()
    set(FONT_FILES ${CORE_FONT_FILES} ${DESKTOP_FONT_FILES})
endif()

foreach(item ${FONT_FILES})
    add_cd_file(FILE "${CMAKE_CURRENT_SOURCE_DIR}/${item}" DESTINATION reactos/Fonts FOR all)
endforeach(item)
