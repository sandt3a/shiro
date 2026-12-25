set -euo pipefail
trap 'echo "Toolbox check failed at line $LINENO: $BASH_COMMAND" >&2' ERR

for tool in gdb gdb-multiarch objdump readelf strings file python3 gcc strace ltrace \
            patchelf analyzeHeadless decompile 7z fd rg xxd jq; do
    command -v "$tool" >/dev/null
done
python3 - <<'PY'
import os
import socket
from pathlib import Path

assert os.getuid() != 0
assert {name for _, name in socket.if_nameindex()} == {"lo"}
assert os.statvfs("/").f_flag & os.ST_RDONLY
assert os.statvfs("/input/sample").f_flag & os.ST_RDONLY
assert Path("/input/sample").read_bytes()
assert not Path("/var/run/docker.sock").exists()
PY
echo 'OK: Python, offline runtime and read-only mounts'

cat > hello.c <<'C'
#include <stdio.h>
int main(void) {
    puts("shiro-smoke");
    return 0;
}
C
gcc -g -O0 hello.c -o hello
gcc -m32 -g -O0 hello.c -o hello32
file hello32 | rg 'ELF 32-bit'
readelf -h hello | rg 'ELF64'
objdump -d hello > hello.asm
rg '<main>:' hello.asm
strings hello > hello.strings
rg -x shiro-smoke hello.strings
test -x "$(patchelf --print-interpreter hello)"
echo 'OK: gcc, file, binutils and patchelf'

gdb -nx -batch -ex 'set disable-randomization off' -ex 'break main' -ex run ./hello > gdb.log
rg 'Breakpoint 1, main' gdb.log
strace -o strace.log -e write ./hello >/dev/null
rg 'write\(1, "shiro-smoke' strace.log
ltrace -o ltrace.log -e puts ./hello >/dev/null
rg 'puts\("shiro-smoke"' ltrace.log
echo 'OK: gdb, strace and ltrace'

decompile hello main > main.c
rg 'main\(' main.c
rg 'puts\("shiro-smoke"' main.c
echo 'OK: Ghidra headless decompilation'
