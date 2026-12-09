# Debugging NobleOS with LLDB and LLVM Tools

NobleOS builds (`amd64-clang-cl`) emit Windows PE/COFF binaries and CodeView PDB
symbol files under `<build-dir>/msvc_pdb/<config>/`. To keep builds
reproducible, binaries link with `/pdbaltpath:%_PDB% /pdbsourcepath:/src`, so
CodeView references name only the `.pdb` basename and PDB source records start
with `/src/`.

## Interactive Kernel Debugging (`tools/testing/debug-kernel.sh`)

`tools/testing/debug-kernel.sh` launches QEMU paused at reset (`-gdb tcp::<port> -S`)
with KVM enabled when `/dev/kvm` is accessible and the same machine options as
`tools/testing/qemu-boot.py` (`bios` or `uefi`), then attaches
`~/.cache/nobleos/llvm/LLVM-23.1.7-Linux-X64/bin/lldb`.

Basic BIOS and UEFI invocations:

```bash
# BIOS boot, hardware breakpoint on KiSystemStartup
tools/testing/debug-kernel.sh out/build/repro-a/bootcd.iso

# UEFI boot (Q35 + OVMF), custom port, breakpoint on NtCreateFile
tools/testing/debug-kernel.sh out/build/repro-a/bootcd.iso \
    --firmware uefi --port 1235 --break NtCreateFile
```

How `debug-kernel.sh` configures LLDB automatically:

1. Sets `target.source-map /src <repo-root>` and adds
   `<build-dir>/msvc_pdb/<config>` to `target.debug-file-search-paths`.
2. Creates the target for `ntoskrnl.exe` (`x86_64-pc-windows-msvc`) and loads
   `msvc_pdb/<config>/ntoskrnl.pdb`.
3. Reads the PE `ImageBase` (`0x400000` for `ntoskrnl.exe`) and computes the
   FreeLDR `KSEG0_BASE` runtime base (`0xFFFFF80000400000`) and slide
   (`0xFFFFF80000000000`).
4. Connects with `gdb-remote 127.0.0.1:<port>` and relocates `ntoskrnl.exe` via
   `target modules load --file "ntoskrnl.exe" --slide 0xfffff80000000000`.
5. Sets hardware breakpoints (`breakpoint set -H ...`), because virtual
   addresses above `0xFFFFF80000000000` are not yet mapped while firmware
   executes at reset.

Notes on stepping and breakpoints:

- When resuming from QEMU reset (`-S`), SeaBIOS/FreeLDR (at `0x18`) or OVMF (at
  `0xfff0`) may stop once with `signal SIGTRAP` on early mode or CPU
  transitions. Enter `continue` (`c`) once more to proceed to the kernel
  breakpoint.
- Under KVM + QEMU's GDB stub, once `ntoskrnl.exe` is mapped and paused at a
  kernel breakpoint, prefer software breakpoints (`breakpoint set -n ...`) for
  subsequent stops in the same session, and prefer `frame select` to move out
  of an inlined header frame or past a prologue before evaluating parameters
  with `frame variable` or `p`.

## Loading a Second Module by Name

FreeLDR places core boot modules in `LoaderBlock->LoadOrderListHead` (and later
`PsLoadedModuleList`). Once stopped at `KiSystemStartup`, you can inspect a
module's runtime base (for example, the second entry, `hal.dll`):

```lldb
(lldb) p ((_LDR_DATA_TABLE_ENTRY *)(LoaderBlock->LoadOrderListHead.Flink->Flink))->BaseDllName
(lldb) p ((_LDR_DATA_TABLE_ENTRY *)(LoaderBlock->LoadOrderListHead.Flink->Flink))->DllBase
```

Pass `--module NAME@BASE` (one or more times) to preload the module and its PDB
at the corresponding slide (`BASE - PE_ImageBase`, wrapped to 64 bits if
relocated below `ImageBase`):

```bash
tools/testing/debug-kernel.sh out/build/repro-a/bootcd.iso \
    --module hal.dll@0xFFFFF80000260000 \
    --break HalInitSystem
```

You can also add a module live inside an active LLDB session:

```lldb
(lldb) target modules add out/build/repro-a/hal/halx86/Debug/hal.dll
(lldb) target symbols add out/build/repro-a/msvc_pdb/Debug/hal.pdb
(lldb) target modules load --file hal.dll --slide 0xfffff80000250000
```

## Crash Address Symbolisation (`llvm-symbolizer`)

When serial logs or a bugcheck report a virtual address (for example
`0xFFFFF80000721FA0` in `ntoskrnl.exe` loaded at `0xFFFFF80000400000`),
subtract the module's runtime load base to obtain the RVA:

```text
RVA = 0xFFFFF80000721FA0 - 0xFFFFF80000400000 = 0x321FA0
```

Pass both `--obj` and `--pdb` along with `--relative-address` to
`llvm-symbolizer`:

```bash
~/.cache/nobleos/llvm/LLVM-23.1.7-Linux-X64/bin/llvm-symbolizer \
    --obj=out/build/repro-a/ntoskrnl/Debug/ntoskrnl.exe \
    --pdb=out/build/repro-a/msvc_pdb/Debug/ntoskrnl.pdb \
    --relative-address 0x321FA0
```

Example output:

```text
KiSystemStartup
/src/ntoskrnl/ke/amd64/kiinit.c:489:0
```

Because `/pdbsourcepath:/src` normalises PDB paths across build directories, the
reported `/src/...` path maps directly to `<repo-root>/...`.

## WinDbg KD Protocol Build (`-D_WINKD_=TRUE`)

Configuring CMake with `-D_WINKD_=TRUE` enables the WinDbg-compatible kernel
debugger transport (`kdcom` over a serial port or named pipe) instead of the
default GDB stub workflow documented above. That `-D_WINKD_=TRUE` configuration
and serial-pipe WinDbg flow were not built or tested in this environment.
