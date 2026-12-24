#!/bin/sh
# Looks for damage that breaks the reader: fuzz/run.sh [SECONDS [IMAGE...]]
#
# Shares the processors, or JOBS of them, among the images, which are names from fixtures/. Keeps
# what it learned in fuzz/corpus/IMAGE for the next run, and any input that broke the reader in
# fuzz/crashes/IMAGE.
set -eu
seconds=${1:-60}
[ $# -eq 0 ] || shift
[ $# -gt 0 ] || set -- v4 v4-512 v5 v5-1k v5-new
cd "$(dirname "$0")"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
./build.sh "$work/fuzz"

jobs=$((${JOBS:-$(getconf _NPROCESSORS_ONLN)} / $#))
[ "$jobs" -gt 0 ] || jobs=1
for name; do
    mkdir -p "corpus/$name" "crashes/$name" "$work/$name"
    zstd -dq "../fixtures/$name.img.zst" -o "$work/$name.img"
    for job in $(seq "$jobs"); do
        # Processes that share a corpus learn from each other.
        FUZZ_IMAGE=$work/$name.img "$work/fuzz" -max_total_time="$seconds" -reload=1 \
            -max_len=72 -len_control=0 -timeout=20 -rss_limit_mb=2048 -print_final_stats=1 \
            -artifact_prefix="crashes/$name/" "corpus/$name" > "$work/$name/$job.log" 2>&1 ||
            touch "$work/$name/$job.failed" &
    done
done
wait
failed=0
for name; do
    rmdir "crashes/$name" 2>/dev/null || true
    walks=$(cat "$work/$name"/*.log | awk '/number_of_executed_units/ { n += $2 } END { print n + 0 }')
    edges=$(cat "$work/$name"/*.log | sed -n 's/^#.* cov: \([0-9]*\) .*/\1/p' | sort -n | tail -1)
    echo "$name: $walks walks, ${edges:-0} edges"
    for f in "$work/$name"/*.failed; do
        [ -e "$f" ] || continue
        failed=1
        grep -v '^#[0-9]' "${f%.failed}.log" | tail -40
        break
    done
done
exit "$failed"
