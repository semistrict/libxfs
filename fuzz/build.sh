#!/bin/sh
# Builds the coverage-guided fuzzer: fuzz/build.sh [OUT]. Needs a clang with libFuzzer and ASan.
set -eu
out=${1:-libxfs-fuzz}
case $out in /*) ;; *) out=$PWD/$out ;; esac
here=$(cd "$(dirname "$0")" && pwd)
clang=${CLANG:-clang}
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT

cd "$here/.."
./blood build libxfs_fuzz --emit cdylib --emit-ir -o "$dir/ir"
cflags=$(sed -n 's/^cflags: //p' "$dir/ir/MANIFEST.txt")

# Everything but the runtime is instrumented. The runtime jumps out of calls when something traps,
# which the sanitizers cannot follow.
for ir in "$dir"/ir/*.ll; do
    case $ir in
        *-rt.ll) printf '%s\n' "$ir" ;;
        *)
            sed 's/^\(attributes #.* = {\) /\1 sanitize_address /' "$ir" > "$ir.tmp"
            mv "$ir.tmp" "$ir"
            printf '%s -fsanitize=fuzzer-no-link,address\n' "$ir"
            ;;
    esac
done > "$dir/files"
# shellcheck disable=SC2086
(cd "$dir" && xargs -P "$(getconf _NPROCESSORS_ONLN)" -L 1 "$clang" -c $cflags -fno-omit-frame-pointer < files)
"$clang" -g -O1 -fsanitize=fuzzer,address -o "$out" "$dir"/*.o "$here/harness.c" -lm

# A fuzzer that is blind or cannot see a trap looks just like one that finds nothing.
nm "$dir"/*.o | grep -q __sanitizer_cov || { echo "no coverage instrumentation" >&2; exit 1; }
nm "$dir"/*.o | grep -q __asan_report || { echo "no address checks" >&2; exit 1; }
if FUZZ_TRAP=1 "$out" -runs=0 > "$dir/trap" 2>&1 || ! grep -q "BLOOD TRAP" "$dir/trap"; then
    echo "a trap goes unnoticed" >&2
    exit 1
fi
