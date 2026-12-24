# Working on libxfs

This is a Blood workspace: the library `libxfs` at the root, the command-line tool `xfsread` in `cli/`, and damage tests and a fuzzer in `fuzz/`.
Use `./blood`, which runs the pinned compiler and installs it if missing.
Run `./blood guide` for syntax/laws, `./blood guide std` for typed stdlib signatures, and `./blood guide list` for all topics.
Run `./blood check` and `./blood test --release` after edits (both auto-sync disk), and `./blood lint` at the end.
Without `--release`, reading the fixtures can pass the 30 seconds a test gets on a busy machine.

- Everything on the device is untrusted.
  Copy a block out once, check it, and parse the copy.
  Bound every count, length and pointer before using it, because out-of-range indexing and overflow trap.
- Errors are typed (`error.blood`).
  Damage is `Corrupt`; never guess past it.
- The format is documented by the kernel headers in `fs/xfs/libxfs/`.
  They are GPL-2.0: take facts from them, not code.
- When a fixture and the reader disagree, find out what the kernel does before changing either.
- `fixtures/make.sh [VARIANT...]` rebuilds images and records.
  `tests/live.py` compares with a running kernel (Linux, root).
- `fuzz/run.sh [SECONDS [IMAGE...]]` fuzzes with libFuzzer (Clang with its runtime libraries).
  Run it after changing how anything is parsed.
  To check that it can still find bugs, remove a bounds check and see it fail.
- A crash input depends on the image it was found in.
  Turn it into a test in `fuzz/damage_tests.blood` when you fix it.
