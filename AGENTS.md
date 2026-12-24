This is a Blood workspace: the library `libxfs` at the root and the command-line tool `xfsread` in `cli/`.
Use `./blood`, which runs the pinned compiler and installs it if missing.
Run `./blood guide` for syntax/laws, `./blood guide std` for typed stdlib signatures, and `./blood guide list` for all topics.
Run `./blood check` and `./blood test` after edits (both auto-sync disk), and `./blood lint` at the end.

- Everything on the device is untrusted. Copy a block out once, check it, and parse the copy. Bound every count, length and pointer before using it, because out-of-range indexing and overflow trap.
- Errors are typed (`error.blood`). Damage is `Corrupt`; never guess past it.
- The format is documented by the kernel headers in `fs/xfs/libxfs/`. They are GPL-2.0: take facts from them, not code.
- When a fixture and the reader disagree, find out what the kernel does before changing either.
- `fixtures/make.sh [VARIANT...]` rebuilds images and records. `tests/live.py` compares with a running kernel (Linux, root).
