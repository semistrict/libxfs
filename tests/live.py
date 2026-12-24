#!/usr/bin/env python3
"""Compares xfsread with the kernel on a filesystem that is in use: `sudo tests/live.py ./xfsread`.

Needs Linux with XFS, root, and mkfs.xfs. Each round mounts one image, changes it at random while
xfsread reads along, and then checks three moments:

  mounted    any answer or error will do, but never a crash, and the log must not pass for clean
  frozen     everything the kernel shows, xfsread --any-log shows too
  unmounted  the log is clean, and everything matches again

It goes on until the log, a ring, has gone round several times.
"""
import errno, os, random, struct, subprocess, sys, tempfile, threading, time

ROUNDS = 8
LAPS = 3
SYNC_EVERY = 3  # each sync writes a log record, which is what moves the log along


def run(*args):
    return subprocess.run(args, capture_output=True)


def must(*args):
    result = run(*args)
    if result.returncode:
        raise SystemExit(f"{' '.join(args)}: exit {result.returncode}: {result.stderr.decode()}")
    return result.stdout


class Churn:
    """Random changes to the tree at `root`."""

    def __init__(self, root, seed):
        self.root, self.rng, self.count = root, random.Random(seed), 0

    def change(self, times):
        rng, files, dirs = self.rng, [], []
        for parent, _, names in os.walk(self.root):
            dirs.append(parent)
            files += [p for n in names if not os.path.islink(p := os.path.join(parent, n))]
        for _ in range(times):
            self.count += 1
            new = lambda kind: os.path.join(rng.choice(dirs), f"{kind}{self.count}-" + "x" * rng.randrange(60))
            try:
                self.one_change(rng, files, dirs, new)
            except OSError as e:
                if e.errno != errno.ENOSPC:
                    raise
                for _ in range(min(50, len(files))):
                    os.unlink(files.pop())

    def one_change(self, rng, files, dirs, new):
        what = rng.random()
        if what < 0.35 or not files:
            files.append(new("file"))
            with open(files[-1], "wb") as f:
                f.write(rng.randbytes(rng.choice([0, 10, 4096, 9000])))
        elif what < 0.45 and len(dirs) < 30:
            dirs.append(new("dir"))
            os.mkdir(dirs[-1])
        elif what < 0.60:
            os.unlink(files.pop(rng.randrange(len(files))))
        elif what < 0.72:
            at = rng.randrange(len(files))
            to = new("moved")
            os.rename(files[at], to)
            files[at] = to
        elif what < 0.85:
            os.setxattr(rng.choice(files), f"user.key{rng.randrange(20)}", rng.randbytes(rng.choice([5, 200, 3000])))
        elif what < 0.95:
            with open(rng.choice(files), "r+b") as f:
                f.seek(rng.randrange(200) * 4096)
                f.write(rng.randbytes(500))
                if self.count % SYNC_EVERY == 0:
                    f.flush()
                    os.fsync(f.fileno())
        else:
            os.symlink("y" * rng.choice([10, 900]), new("link"))


def compare(xfsread, image, root, *flags):
    """Checks every directory, link and file; returns how many."""
    count = 0
    for parent, dirs, files in os.walk(root):
        inside = os.path.relpath(parent, root)
        got = sorted(must(xfsread, "ls", *flags, image, inside).decode().splitlines())
        assert got == sorted(dirs + files), f"{inside}: {set(got) ^ set(dirs + files)}"
        count += 1
        for name in files:
            path, at = os.path.join(parent, name), os.path.join(inside, name)
            about = must(xfsread, "stat", *flags, image, at).decode()
            if os.path.islink(path):
                assert f"target     {os.readlink(path)}\n" in about, f"{at}: {about}"
            else:
                with open(path, "rb") as f:
                    assert must(xfsread, "cat", *flags, image, at) == f.read(), f"{at}: contents"
                want = sorted(f"{x}, {len(os.getxattr(path, x))} bytes" for x in os.listxattr(path))
                got = sorted(l.split(None, 1)[1] for l in about.splitlines() if l.startswith("attribute"))
                assert got == want, f"{at}: {got} != {want}"
            count += 1
    return count


def log_lap(image):
    """The number of the lap the log is in: its first unit starts with it, or with a magic and then it."""
    with open(image, "rb") as f:
        f.seek(48)
        f.seek(struct.unpack(">Q", f.read(8))[0] * 4096)
        first, second = struct.unpack(">II", f.read(8))
    return second if first == 0xFEEDBABE else first


def main(xfsread):
    totals = {"mounted": 0, "frozen": 0, "unmounted": 0}
    with tempfile.TemporaryDirectory() as work:
        image, root = f"{work}/disk.img", f"{work}/mnt"
        os.mkdir(root)
        must("truncate", "-s", "40M", image)
        must("mkfs.xfs", "-q", "--unsupported", "-d", "agcount=1", image)
        churn = Churn(root, seed=7)
        crashes = []

        def read_along(stop):
            while not stop.is_set():
                for args in (["ls", "-l", "--any-log", image], ["info", "--any-log", image]):
                    result = run(xfsread, *args)
                    totals["mounted"] += 1
                    if result.returncode not in (0, 1):
                        crashes.append((args, result))

        rounds = 0
        while rounds < ROUNDS or log_lap(image) < LAPS:
            must("mount", "-o", "loop", image, root)
            try:
                stop = threading.Event()
                reader = threading.Thread(target=read_along, args=(stop,))
                reader.start()
                try:
                    churn.change(400)
                finally:
                    stop.set()
                    reader.join()
                assert not crashes, crashes[0]
                must("fsfreeze", "-f", root)
                try:
                    assert run(xfsread, "info", image).returncode == 1, "a mounted filesystem passed for clean"
                    if rounds < ROUNDS:
                        totals["frozen"] += compare(xfsread, image, root, "--any-log")
                finally:
                    must("fsfreeze", "-u", root)
            finally:
                must("umount", root)
            must(xfsread, "info", image)
            if rounds < ROUNDS:
                must("mount", "-o", "loop,ro,norecovery", image, root)
                try:
                    # Through the block device this time.
                    device = must("findmnt", "-n", "-o", "SOURCE", root).decode().strip()
                    totals["unmounted"] += compare(xfsread, device, root)
                finally:
                    must("umount", root)
            rounds += 1
        print(f"{rounds} rounds, log on lap {log_lap(image)}, checks: {totals}")


if __name__ == "__main__":
    main(os.path.abspath(sys.argv[1]))
