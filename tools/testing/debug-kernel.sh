#!/usr/bin/env bash
#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Boot NobleOS under QEMU with GDB stub and attach LLDB with PDB symbols
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

DEFAULT_LLDB="${HOME}/.cache/nobleos/llvm/LLVM-23.1.7-Linux-X64/bin/lldb"
LLDB_BIN="${LLDB:-${DEFAULT_LLDB}}"
QEMU_BIN="${QEMU_BIN:-qemu-system-x86_64}"
OVMF_CODE="${OVMF_CODE:-/usr/share/OVMF/OVMF_CODE_4M.fd}"
OVMF_VARS="${OVMF_VARS:-/usr/share/OVMF/OVMF_VARS_4M.fd}"

ISO_PATH=""
BUILD_DIR=""
CONFIG="Debug"
FIRMWARE="bios"
PORT="1234"
MEMORY="2048"
SMP="2"
SERIAL_SPEC=""
BATCH_FILE=""
NO_BREAK="0"
PRINT_ONLY="0"

declare -a BREAKPOINTS=()
declare -a EXTRA_MODULES=()
declare -a EXTRA_COMMANDS=()

usage() {
    cat <<'EOF'
Usage: debug-kernel.sh [options] [iso-or-build-dir]

Boot a NobleOS ISO under QEMU with -gdb tcp::<port> -S (using KVM when
available and matching tools/testing/qemu-boot.py machine settings) and
attach LLDB with ntoskrnl.exe + PDB symbols relocated to the runtime base
derived from the PE ImageBase (0xFFFFF80000400000 by default).

Options:
  --iso PATH            Boot ISO (default: <build-dir>/bootcd.iso)
  --build-dir PATH      Build directory containing PE binaries and msvc_pdb/
  --config NAME         CMake configuration directory name (default: Debug)
  --firmware MODE       Firmware mode: bios or uefi (default: bios)
  --port PORT           QEMU GDB stub TCP port (default: 1234)
  --memory MB           Guest RAM in MiB (default: 2048)
  --smp COUNT           Guest vCPU count (default: 2)
  --break SYM_OR_ADDR   Set hardware breakpoint at symbol or 0xADDR (repeatable;
                        default: KiSystemStartup unless --no-break is given)
  --no-break            Do not add the default KiSystemStartup breakpoint
  --module NAME@BASE    Load an additional module + PDB by name at runtime BASE
                        (repeatable; accepts @, : or = separator, e.g.
                        hal.dll@0xFFFFF80000260000)
  --serial SPEC         Optional QEMU -serial argument (e.g. file:serial.log)
  --lldb PATH           LLDB binary path
                        (default: $LLDB or ~/.cache/nobleos/llvm/LLVM-23.1.7-Linux-X64/bin/lldb)
  --ovmf-code PATH      OVMF code fd for uefi (default: /usr/share/OVMF/OVMF_CODE_4M.fd)
  --ovmf-vars PATH      OVMF vars template fd for uefi (default: /usr/share/OVMF/OVMF_VARS_4M.fd)
  --batch FILE          Execute LLDB in batch mode with extra commands from FILE
  --command CMD         Append an LLDB command after initial setup (repeatable)
  --print-only          Print the QEMU command and generated LLDB script, then exit
  -h, --help            Show this help message and exit
EOF
}

require_value() {
    if [[ $# -lt 2 || -z "$2" ]]; then
        echo "error: option '$1' requires a value" >&2
        exit 2
    fi
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --iso)
            require_value "$@"
            ISO_PATH="$2"
            shift 2
            ;;
        --build-dir)
            require_value "$@"
            BUILD_DIR="$2"
            shift 2
            ;;
        --config)
            require_value "$@"
            CONFIG="$2"
            shift 2
            ;;
        --firmware)
            require_value "$@"
            FIRMWARE="$2"
            shift 2
            ;;
        --port)
            require_value "$@"
            PORT="$2"
            shift 2
            ;;
        --memory)
            require_value "$@"
            MEMORY="$2"
            shift 2
            ;;
        --smp)
            require_value "$@"
            SMP="$2"
            shift 2
            ;;
        --break)
            require_value "$@"
            BREAKPOINTS+=("$2")
            shift 2
            ;;
        --no-break)
            NO_BREAK="1"
            shift
            ;;
        --module)
            require_value "$@"
            EXTRA_MODULES+=("$2")
            shift 2
            ;;
        --serial)
            require_value "$@"
            SERIAL_SPEC="$2"
            shift 2
            ;;
        --lldb)
            require_value "$@"
            LLDB_BIN="$2"
            shift 2
            ;;
        --ovmf-code)
            require_value "$@"
            OVMF_CODE="$2"
            shift 2
            ;;
        --ovmf-vars)
            require_value "$@"
            OVMF_VARS="$2"
            shift 2
            ;;
        --batch)
            require_value "$@"
            BATCH_FILE="$2"
            shift 2
            ;;
        --command)
            require_value "$@"
            EXTRA_COMMANDS+=("$2")
            shift 2
            ;;
        --print-only)
            PRINT_ONLY="1"
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        -*)
            echo "error: unknown option '$1'" >&2
            usage >&2
            exit 2
            ;;
        *)
            if [[ -d "$1" ]]; then
                if [[ -z "${BUILD_DIR}" ]]; then
                    BUILD_DIR="$1"
                else
                    echo "error: unexpected positional argument '$1'" >&2
                    exit 2
                fi
            elif [[ -z "${ISO_PATH}" ]]; then
                ISO_PATH="$1"
            else
                echo "error: unexpected positional argument '$1'" >&2
                exit 2
            fi
            shift
            ;;
    esac
done

case "${FIRMWARE}" in
    bios|uefi) ;;
    *)
        echo "error: --firmware must be 'bios' or 'uefi' (got '${FIRMWARE}')" >&2
        exit 2
        ;;
esac

if ! [[ "${PORT}" =~ ^[0-9]+$ ]] || (( PORT < 1 || PORT > 65535 )); then
    echo "error: invalid --port '${PORT}'" >&2
    exit 2
fi

if [[ "${NO_BREAK}" == "0" && ${#BREAKPOINTS[@]} -eq 0 ]]; then
    BREAKPOINTS=("KiSystemStartup")
fi

if [[ -z "${BUILD_DIR}" && -n "${ISO_PATH}" ]]; then
    ISO_DIR="$(cd "$(dirname "${ISO_PATH}")" && pwd)"
    if [[ -d "${ISO_DIR}/ntoskrnl" || -d "${ISO_DIR}/msvc_pdb" ]]; then
        BUILD_DIR="${ISO_DIR}"
    fi
fi

if [[ -z "${BUILD_DIR}" ]]; then
    for candidate in \
        "${REPO_ROOT}/out/build/repro-a" \
        "${REPO_ROOT}/out/build/amd64-clang-cl"; do
        if [[ -d "${candidate}/ntoskrnl" ]]; then
            BUILD_DIR="${candidate}"
            break
        fi
    done
fi

if [[ -z "${BUILD_DIR}" || ! -d "${BUILD_DIR}" ]]; then
    echo "error: could not locate build directory; pass --build-dir PATH" >&2
    exit 1
fi
BUILD_DIR="$(cd "${BUILD_DIR}" && pwd)"

if [[ -z "${ISO_PATH}" ]]; then
    ISO_PATH="${BUILD_DIR}/bootcd.iso"
fi

if [[ "${PRINT_ONLY}" == "0" && ! -f "${ISO_PATH}" ]]; then
    echo "error: ISO not found: ${ISO_PATH}" >&2
    exit 1
fi

if [[ -n "${BATCH_FILE}" && ! -f "${BATCH_FILE}" ]]; then
    echo "error: batch file not found: ${BATCH_FILE}" >&2
    exit 1
fi

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/nobleos-debug.XXXXXX")"
QEMU_PID=""
cleanup() {
    if [[ -n "${QEMU_PID}" ]]; then
        kill "${QEMU_PID}" 2>/dev/null || true
        wait "${QEMU_PID}" 2>/dev/null || true
    fi
    rm -rf "${WORK_DIR}"
}
trap cleanup EXIT

LLDB_SCRIPT="${WORK_DIR}/init.lldb"

python3 - "${REPO_ROOT}" "${BUILD_DIR}" "${CONFIG}" "${PORT}" "${LLDB_SCRIPT}" \
    "${BREAKPOINTS[@]+"${BREAKPOINTS[@]}"}" \
    "--modules--" "${EXTRA_MODULES[@]+"${EXTRA_MODULES[@]}"}" \
    "--commands--" "${EXTRA_COMMANDS[@]+"${EXTRA_COMMANDS[@]}"}" \
    "--batch--" "${BATCH_FILE}" <<'PY'
import os
import re
import struct
import sys

KSEG0_BASE = 0xFFFFF80000000000
MASK_64 = 0xFFFFFFFFFFFFFFFF

repo_root, build_dir, config, port_str, lldb_script = sys.argv[1:6]
rest = sys.argv[6:]
mod_idx = rest.index("--modules--")
cmd_idx = rest.index("--commands--")
batch_idx = rest.index("--batch--")

breakpoints = rest[:mod_idx]
module_specs = rest[mod_idx + 1:cmd_idx]
extra_commands = rest[cmd_idx + 1:batch_idx]
batch_file = rest[batch_idx + 1] if batch_idx + 1 < len(rest) else ""


def read_pe_image_base(path):
    with open(path, "rb") as f:
        dos = f.read(64)
        if len(dos) < 64 or dos[:2] != b"MZ":
            raise ValueError(f"Not a PE binary: {path}")
        e_lfanew = struct.unpack_from("<I", dos, 0x3C)[0]
        f.seek(e_lfanew)
        pe_hdr = f.read(64)
    if len(pe_hdr) < 64 or pe_hdr[:4] != b"PE\x00\x00":
        raise ValueError(f"Missing PE signature in {path}")
    magic = struct.unpack_from("<H", pe_hdr, 24)[0]
    if magic == 0x20B:
        return struct.unpack_from("<Q", pe_hdr, 24 + 24)[0]
    if magic == 0x10B:
        return struct.unpack_from("<I", pe_hdr, 24 + 28)[0]
    raise ValueError(f"Unsupported PE optional magic {magic:#x} in {path}")


def build_module_index():
    preferred = {}
    fallback = {}
    for root, dirs, files in os.walk(build_dir):
        dirs[:] = [
            d for d in dirs
            if d not in ("CMakeFiles", "host-tools", "msvc_pdb", ".git")
        ]
        target_map = preferred if os.path.basename(root) == config else fallback
        for fn in files:
            target_map.setdefault(fn.lower(), os.path.join(root, fn))
    merged = dict(fallback)
    merged.update(preferred)
    return merged


def find_module(index, name):
    candidates = [name]
    if "." not in os.path.basename(name):
        candidates.extend(f"{name}{ext}" for ext in (".dll", ".sys", ".exe"))
    for cand in candidates:
        if os.path.isfile(cand):
            return os.path.abspath(cand)
        hit = index.get(cand.lower())
        if hit:
            return hit
    raise FileNotFoundError(f"Module '{name}' not found under {build_dir} ({config})")


def find_pdb(pe_path):
    base = os.path.basename(pe_path)
    stem, _ = os.path.splitext(base)
    pdb_dir = os.path.join(build_dir, "msvc_pdb", config)
    candidates = [
        os.path.join(pdb_dir, f"{stem}.pdb"),
        os.path.join(pdb_dir, f"{base}.pdb"),
        os.path.join(os.path.dirname(pe_path), f"{stem}.pdb"),
        os.path.join(os.path.dirname(pe_path), f"{base}.pdb"),
    ]
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


def parse_module_spec(spec):
    for sep in ("@", ":", "="):
        if sep in spec:
            name, addr_str = spec.split(sep, 1)
            if not name or not addr_str:
                break
            return name, int(addr_str, 0)
    raise ValueError(
        f"Invalid --module '{spec}'; expected NAME@BASE (e.g. hal.dll@0xFFFFF80000260000)"
    )


def lldb_quote(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def compute_slide(runtime_base, image_base):
    return (runtime_base - image_base) & MASK_64


mod_index = build_module_index()
ntos_exe = find_module(mod_index, "ntoskrnl.exe")
ntos_pdb = find_pdb(ntos_exe)
if not ntos_pdb:
    raise FileNotFoundError(f"ntoskrnl.pdb not found under {build_dir}")

ntos_image_base = read_pe_image_base(ntos_exe)
if ntos_image_base >= 0xFFFF800000000000:
    ntos_runtime_base = ntos_image_base
else:
    ntos_runtime_base = KSEG0_BASE | (ntos_image_base & 0x00007FFFFFFFFFFF)
ntos_slide = compute_slide(ntos_runtime_base, ntos_image_base)

pdb_dir = os.path.join(build_dir, "msvc_pdb", config)
lines = [
    f"settings set target.source-map /src {lldb_quote(repo_root)}",
    f"settings set target.debug-file-search-paths {lldb_quote(pdb_dir)}",
    f"target create --arch x86_64-pc-windows-msvc {lldb_quote(ntos_exe)}",
    f"target symbols add {lldb_quote(ntos_pdb)}",
]

loaded_modules = [(os.path.basename(ntos_exe), ntos_image_base, ntos_runtime_base, ntos_slide)]
for spec in module_specs:
    mod_name, mod_base = parse_module_spec(spec)
    mod_exe = find_module(mod_index, mod_name)
    mod_pdb = find_pdb(mod_exe)
    mod_image_base = read_pe_image_base(mod_exe)
    mod_slide = compute_slide(mod_base, mod_image_base)
    lines.append(f"target modules add {lldb_quote(mod_exe)}")
    if mod_pdb:
        lines.append(f"target symbols add {lldb_quote(mod_pdb)}")
    loaded_modules.append((os.path.basename(mod_exe), mod_image_base, mod_base, mod_slide))

lines.append(f"gdb-remote 127.0.0.1:{int(port_str)}")
for mod_file, _, _, slide in loaded_modules:
    lines.append(f"target modules load --file {lldb_quote(mod_file)} --slide {slide:#x}")

hex_addr_re = re.compile(r"^0[xX][0-9a-fA-F]+$")
for bp in breakpoints:
    if hex_addr_re.match(bp):
        lines.append(f"breakpoint set -H -a {bp}")
    else:
        lines.append(f"breakpoint set -H -n {bp}")

if batch_file:
    with open(batch_file, "r", encoding="utf-8") as bf:
        lines.extend(line.rstrip("\n") for line in bf)

lines.extend(extra_commands)

with open(lldb_script, "w", encoding="utf-8") as out:
    out.write("\n".join(lines) + "\n")

for mod_file, img_base, rt_base, slide in loaded_modules:
    print(
        f"Module {mod_file}: PE ImageBase={img_base:#x}, "
        f"runtime={rt_base:#x}, slide={slide:#x}"
    )
PY

declare -a KVM_ARGS=(-cpu max)
if [[ -r /dev/kvm && -w /dev/kvm ]]; then
    KVM_ARGS=(-enable-kvm -cpu host)
fi

declare -a QEMU_CMD=("${QEMU_BIN}" "${KVM_ARGS[@]}")
if [[ "${FIRMWARE}" == "uefi" ]]; then
    if [[ "${PRINT_ONLY}" == "0" ]]; then
        if [[ ! -f "${OVMF_CODE}" || ! -f "${OVMF_VARS}" ]]; then
            echo "error: OVMF firmware not found (${OVMF_CODE}, ${OVMF_VARS})" >&2
            exit 1
        fi
        cp "${OVMF_VARS}" "${WORK_DIR}/ovmf_vars.fd"
        VARS_PATH="${WORK_DIR}/ovmf_vars.fd"
    else
        VARS_PATH="${WORK_DIR}/ovmf_vars.fd"
    fi
    QEMU_CMD+=(
        -machine q35
        -drive "if=pflash,format=raw,readonly=on,file=${OVMF_CODE}"
        -drive "if=pflash,format=raw,file=${VARS_PATH}"
    )
fi

QEMU_CMD+=(
    -m "${MEMORY}"
    -smp "${SMP}"
    -cdrom "${ISO_PATH}"
    -boot d
    -display none
    -no-reboot
)

if [[ -n "${SERIAL_SPEC}" ]]; then
    QEMU_CMD+=(-serial "${SERIAL_SPEC}")
fi

QEMU_CMD+=(-gdb "tcp::${PORT}" -S)

if [[ "${PRINT_ONLY}" == "1" ]]; then
    printf 'QEMU:'
    printf ' %q' "${QEMU_CMD[@]}"
    printf '\n\n--- LLDB init script ---\n'
    cat "${LLDB_SCRIPT}"
    exit 0
fi

if [[ ! -x "${LLDB_BIN}" ]]; then
    if command -v lldb >/dev/null 2>&1; then
        LLDB_BIN="$(command -v lldb)"
    else
        echo "error: lldb not found at ${LLDB_BIN}" >&2
        exit 1
    fi
fi

if ! command -v "${QEMU_BIN}" >/dev/null 2>&1; then
    echo "error: ${QEMU_BIN} not found in PATH" >&2
    exit 1
fi

"${QEMU_CMD[@]}" &
QEMU_PID=$!

python3 - "${PORT}" "${QEMU_PID}" <<'PY'
import os
import socket
import sys
import time

port = int(sys.argv[1])
pid = int(sys.argv[2])
deadline = time.time() + 15.0
while time.time() < deadline:
    try:
        os.kill(pid, 0)
    except OSError:
        sys.exit("QEMU exited before opening GDB stub")
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            sys.exit(0)
    except OSError:
        time.sleep(0.1)
sys.exit(f"Timed out waiting for QEMU GDB stub on port {port}")
PY

if [[ -n "${BATCH_FILE}" ]]; then
    "${LLDB_BIN}" -b -s "${LLDB_SCRIPT}"
else
    echo "Hint: enter 'c' to boot to your breakpoint (if QEMU stops once at 0x18 or 0xfff0 on firmware/long-mode transition, enter 'c' once more)."
    "${LLDB_BIN}" -s "${LLDB_SCRIPT}"
fi
