"""Builds the XFS test images and records what each one holds.

Runs as root inside the container that make.sh starts. Each variant leaves two files here:

  NAME.img.zst    the filesystem image
  NAME.jsonl.zst  one JSON object per file, as reported by an independent reader

The independent reader is the Linux XFS driver wherever it can mount the variant. Current kernels
refuse version 4 and case-insensitive filesystems, so mkfs.xfs copies a tree into those and the
record describes the tree it copied.
"""
import array, atexit, ctypes, fcntl, hashlib, itertools, json, os, socket, stat, struct, subprocess, sys

OUT = "/fixtures"
WORK = "/work"
FULL_SAMPLE = 8 << 20
MAX_EXTENTS = 1000


def run(*args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL)


# ── What goes into an image ──────────────────────────────────────────────────────────────────


def pattern(seed, size):
    """Bytes that differ between blocks yet compress to almost nothing."""
    return b"".join(struct.pack(">IIQ", seed, n, n * 16) for n in range(size // 16 + 1))[:size]


def put(path, data=b"", at=0):
    fd = os.open(path, os.O_CREAT | os.O_WRONLY, 0o644)
    os.pwrite(fd, data, at)
    os.close(fd)


def scatter(path, count, step, size):
    """A file of `count` separate extents."""
    fd = os.open(path, os.O_CREAT | os.O_WRONLY, 0o644)
    for i in range(count):
        os.pwrite(fd, pattern(i, size), i * step)
    os.close(fd)


def names(directory, target, wanted):
    """Fills `directory` with hard links, which cost a name and no inode."""
    os.mkdir(directory)
    for name in wanted:
        os.link(target, os.path.join(os.fsencode(directory), name))


def name_hash(name):
    rol = lambda x, n: ((x << n) | (x >> (32 - n))) & 0xFFFFFFFF
    h = 0
    for i in range(0, len(name), 4):
        a, b, c, d = name[i : i + 4]
        h = (a << 21) ^ (b << 14) ^ (c << 7) ^ d ^ rol(h, 28)
    return h


def colliding_names(count):
    """Names that all share one hash: any sequence built from two chunks whose hashes agree."""
    seen = {}
    letters = b"abcdefghijklmnopqrstuvwxyz"
    for chars in itertools.product(letters, repeat=5):
        chunk = b"pad" + bytes(chars)
        twin = seen.setdefault(name_hash(chunk), chunk)
        if twin != chunk:
            break
    else:
        raise SystemExit("no colliding chunks")
    bits = count.bit_length()
    return [b"".join((chunk, twin)[n >> b & 1] for b in range(bits)) for n in range(count)]


def set_project(path, project):
    run("xfs_io", "-c", f"chproj {project}", path)


def fill(root, block, node_names=1500, collisions=600, extents=300, attributes=250):
    """The tree every variant carries. `block` is the filesystem block size."""
    os.chdir(root)
    put("empty")
    put("hello.txt", b"hello, xfs\n")
    put("blocks.bin", pattern(1, 3 * block + 17))
    put("sparse.bin", pattern(2, 5000), 1 << 20)
    put("sparse.bin", pattern(3, 100), 3 << 20)
    os.truncate("sparse.bin", (3 << 20) + 12345)
    put("huge.bin", b"far away", (1 << 40) + 77)
    scatter("scattered.bin", extents, 2 * block, block)

    put("linked", b"many names\n")
    names("short", "linked", [b"one", b"two", b"\xff\xfe not utf-8"])
    names("block", "linked", [b"entry-%03d" % n for n in range(30)] + [b"n" * 255])
    names("leaf", "linked", [b"leaf entry number %04d" % n for n in range(260)])
    names("node", "linked", [b"node entry number %05d" % n for n in range(node_names)])
    names("collide", "linked", colliding_names(collisions))
    os.makedirs("a/b/c")
    put("a/b/c/deep", b"deep\n")
    os.mkdir("vacant")

    os.symlink("hello.txt", "link-short")
    os.symlink("/a/b/../b/c/deep", "link-absolute")
    os.symlink("../../a/b", "a/b/link-dir")
    os.symlink("nowhere", "link-dangling")
    os.symlink("loop-2", "loop-1")
    os.symlink("loop-1", "loop-2")
    os.symlink("./" * 500 + "hello.txt", "link-long")

    os.mknod("null", stat.S_IFCHR | 0o666, os.makedev(1, 3))
    os.mkfifo("fifo", 0o600)
    socket.socket(socket.AF_UNIX).bind("socket")

    put("owned", b"x")
    os.chown("owned", 4000000000, 3000000000)
    os.chmod("owned", 0o6751)
    os.chmod("vacant", 0o1777)

    put("attr-short", b"x")
    os.setxattr("attr-short", "user.color", b"blue")
    os.setxattr("attr-short", "trusted.color", b"red")
    put("attr-leaf", b"x")
    for n in range(20):
        os.setxattr("attr-leaf", f"user.key-{n:02}", b"value %02d " % n * 4)
    put("attr-node", b"x")
    for n in range(attributes):
        os.setxattr("attr-node", f"user.a rather long attribute name {n:04}", pattern(n, 40))
    put("attr-remote", b"x")
    os.setxattr("attr-remote", "user.10000", pattern(5, 10000))
    os.setxattr("attr-remote", "user.65536", pattern(6, 65536))
    os.setxattr("a", "user.on-a-directory", b"yes")

    os.utime("hello.txt", ns=(1_500_000_000_123456789, 1_600_000_000_987654321))
    os.utime("empty", ns=(-86400 * 10**9, -86400 * 10**9 + 5))


def fill_kernel_only(root, block):
    """States that only a mounted filesystem gets into."""
    os.chdir(root)
    run("xfs_io", "-f", "-c", f"falloc 0 {64 * block}", "-c", f"pwrite -q {8 * block} {block}", "unwritten.bin")
    for n in range(0, 260, 3):
        os.unlink(f"leaf/leaf entry number {n:04}")
    for n in range(0, 1500, 2):
        os.unlink(f"node/node entry number {n:05}")
    for n in range(0, 250, 5):
        os.removexattr("attr-node", f"user.a rather long attribute name {n:04}")
    os.mknod("disk", stat.S_IFBLK | 0o660, os.makedev(259, 70000))  # mkfs.xfs would open it
    os.setxattr("attr-short", "user.empty", b"")  # mkfs.xfs would leave it out
    put("projected", b"x")
    set_project("projected", 70000)
    os.sync()


def fragment_free_space(root, block):
    """Leaves only single free blocks, so later multi-block directory blocks come in pieces."""
    os.chdir(root)
    fd = os.open("comb", os.O_CREAT | os.O_RDWR, 0o644)
    run("xfs_io", "-x", "-c", "resblks 0", ".")
    size = 0
    for chunk in (1024, 64, 1):
        while True:
            try:
                os.posix_fallocate(fd, size, chunk * block)
            except OSError:
                break
            size += chunk * block
    os.ftruncate(fd, size)
    keep_size, punch_hole = 1, 2
    libc = ctypes.CDLL(None, use_errno=True)
    libc.fallocate.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_long, ctypes.c_long]
    for at in range(0, size, 2 * block):
        if libc.fallocate(fd, keep_size | punch_hole, at, block):
            raise OSError(ctypes.get_errno(), "punch")
    os.close(fd)
    os.sync()


# ── What an independent reader says is in it ─────────────────────────────────────────────────


def digest(data):
    return hashlib.sha256(data).hexdigest()


def samples(path, size):
    """Byte ranges to compare: everything if that is small, else the parts that hold data."""
    fd = os.open(path, os.O_RDONLY | os.O_NOATIME)
    if size <= FULL_SAMPLE:
        wanted = [(0, size)]
        if size > 9000:
            wanted.append((5000, 3001))
    else:
        try:
            first = os.lseek(fd, 0, os.SEEK_DATA)
        except OSError:  # nothing was ever written
            first = size // 2
        wanted = [(0, 4096), (max(first - 100, 0), 8192), (size - 3, 3)]
    out = []
    for at, length in wanted:
        data = os.pread(fd, length, at)
        out.append({"at": at, "len": len(data), "sha256": digest(data)})
    os.close(fd)
    return out


def extents(path, size):
    """The stored ranges of a file and where they are on the device, joined where they touch."""
    out = []
    at = 0
    fd = os.open(path, os.O_RDONLY | os.O_NOATIME)
    while at < size and len(out) < MAX_EXTENTS:
        request = bytearray(struct.pack("QQIIII", at, size - at, 0, 0, 64, 0) + bytes(64 * 56))
        fcntl.ioctl(fd, 0xC020660B, request)  # FS_IOC_FIEMAP
        found = struct.unpack_from("I", request, 20)[0]
        if not found:
            break
        for n in range(found):
            first, device, length, _, _, flags = struct.unpack_from("QQQQQI", request, 32 + n * 56)
            at = first + length
            if first >= size:
                break
            # The kernel reports whole blocks, also past the end of the file.
            new = {"at": first, "len": min(length, size - first), "device": device, "unwritten": bool(flags & 0x800)}
            last = out[-1] if out else None
            if last and last["unwritten"] == new["unwritten"] and all(last[k] + last["len"] == new[k] for k in ("at", "device")):
                last["len"] += new["len"]
            else:
                out.append(new)
    os.close(fd)
    return out[:MAX_EXTENTS]


def project_of(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOATIME)
    raw = array.array("I", [0] * 7)
    fcntl.ioctl(fd, 0x801C581F, raw)  # FS_IOC_FSGETXATTR
    os.close(fd)
    return raw[3]


KINDS = {
    stat.S_IFREG: "Regular", stat.S_IFDIR: "Directory", stat.S_IFLNK: "Symlink",
    stat.S_IFCHR: "CharDevice", stat.S_IFBLK: "BlockDevice", stat.S_IFIFO: "Fifo",
    stat.S_IFSOCK: "Socket",
}


def describe(root, rel, mounted):
    path = os.path.join(root, rel) if rel else root
    s = os.lstat(path)
    kind = KINDS[stat.S_IFMT(s.st_mode)]
    mtime = s.st_mtime_ns if mounted or rel else 0  # mkfs.xfs gives the root a time of its own
    device = kind in ("CharDevice", "BlockDevice")
    openable = kind in ("Regular", "Directory")
    return {
        "path": rel.hex(),
        "kind": kind,
        "mode": stat.S_IMODE(s.st_mode),
        "uid": s.st_uid,
        "gid": s.st_gid,
        "project": project_of(path) if openable else 0,
        "links": s.st_nlink,
        "size": s.st_size if mounted or kind != "Directory" else 0,
        "major": os.major(s.st_rdev) if device else 0,
        "minor": os.minor(s.st_rdev) if device else 0,
        "mtime": mtime // 10**9,
        "mtime_nanos": mtime % 10**9,
        # A copied tree gets new inode numbers and change times, and its directories new layouts.
        "ino": s.st_ino if mounted else 0,
        "ctime": s.st_ctime_ns // 10**9 if mounted else 0,
        "ctime_nanos": s.st_ctime_ns % 10**9 if mounted else 0,
        "target": os.readlink(path).hex() if kind == "Symlink" else "",
        "samples": samples(path, s.st_size) if kind == "Regular" else [],
        "extents": extents(path, s.st_size) if mounted and kind == "Regular" else [],
        "xattrs": sorted(
            (
                {"name": name, "len": len(value), "sha256": digest(value)}
                for name in os.listxattr(path, follow_symlinks=False)
                for value in [os.getxattr(path, name, follow_symlinks=False)]
            ),
            key=lambda x: x["name"],
        ),
    }


def record(root, name, mounted=True):
    root = os.fsencode(root)
    lines = [describe(root, b"", mounted)]
    for parent, dirs, files in os.walk(root):
        for leaf in dirs + files:
            lines.append(describe(root, os.path.relpath(os.path.join(parent, leaf), root), mounted))
    lines.sort(key=lambda line: line["path"])
    with open(f"{WORK}/{name}.jsonl", "w") as out:
        for line in lines:
            out.write(json.dumps(line, separators=(",", ":")) + "\n")


# ── Variants ─────────────────────────────────────────────────────────────────────────────────


def attach(path):
    """A loop device for `path` that lasts until this process ends."""
    with open(f"{WORK}/loop.lock", "w") as lock:  # losetup looks for a free one unlocked
        fcntl.flock(lock, fcntl.LOCK_EX)
        device = subprocess.run(["losetup", "--find", "--show", path], check=True, capture_output=True, text=True)
    device = device.stdout.strip()
    atexit.register(run, "losetup", "--detach", device)
    return device


class Image:
    def __init__(self, name, size, *mkfs):
        self.name, self.path, self.mnt = name, f"{WORK}/{name}.img", f"{WORK}/{name}.mnt"
        os.makedirs(self.mnt, exist_ok=True)
        run("truncate", "-s", size, self.path)
        run("mkfs.xfs", "-q", "--unsupported", *mkfs, self.path)
        self.device = attach(self.path)

    def mount(self, options="rw"):
        run("mount", "-o", options, self.device, self.mnt)

    def umount(self):
        os.chdir("/")
        run("umount", self.mnt)

    def record(self):
        """Reads the finished image back through a fresh mount that cannot change it."""
        self.mount("ro,norecovery")
        record(self.mnt, self.name)
        self.umount()

    def publish(self, source=None, suffix=""):
        for part in ("img", "jsonl"):
            path = source if source and part == "img" else f"{WORK}/{self.name}.{part}"
            if os.path.exists(path):
                run("zstd", "-q", "-f", "-19", "--long=25", "-T1", path, "-o", f"{OUT}/{self.name}{suffix}.{part}.zst")


def mounted_variant(name, size, block, *mkfs, **sizes):
    image = Image(name, size, "-b", f"size={block}", *mkfs)
    image.mount()
    fill(image.mnt, block, **sizes)
    fill_kernel_only(image.mnt, block)
    image.umount()
    image.record()
    image.publish()


def copied_variant(name, size, block, *mkfs, **sizes):
    source = Image(f"{name}-source", "64M")
    source.mount()
    fill(source.mnt, block, **sizes)
    os.sync()
    image = Image(name, size, "-b", f"size={block}", *mkfs, "-p", source.mnt)
    record(source.mnt, name, mounted=False)
    source.umount()
    image.publish()


def v5():
    """What mkfs.xfs makes by default, with a reflinked file and dates past 2038."""
    image = Image("v5", "24M")
    image.mount()
    fill(image.mnt, 4096)
    fill_kernel_only(image.mnt, 4096)
    run("cp", "--reflink=always", "blocks.bin", "reflinked.bin")
    os.utime("owned", ns=(0, 4_102_444_800_000000001))
    image.umount()
    image.record()
    image.publish()


def v5_small_blocks():
    """1 KiB blocks: deeper trees, multi-block directory blocks, and several allocation groups."""
    mounted_variant("v5-1k", "54M", 1024, "-n", "size=4096", "-m", "rmapbt=1", "-d", "agcount=3",
                    extents=1500)


def v5_old():
    """Version 5 as first released: 32-bit times and extent counts; large inodes and sectors."""
    mounted_variant("v5-old", "24M", 4096, "-s", "size=4096", "-i", "size=2048,nrext64=0,sparse=0,exchange=0",
                    "-n", "parent=0", "-m", "bigtime=0,inobtcount=0,finobt=0,reflink=0,rmapbt=0")


def v5_new():
    """The newest on-disk features: parent pointers, a metadata directory, file exchange."""
    mounted_variant("v5-new", "40M", 4096, "-n", "parent=1", "-m", "metadir=1", "-i", "exchange=1")


def v5_fragmented():
    """Directory blocks whose filesystem blocks are not next to each other."""
    image = Image("v5-fragmented", "20M", "-b", "size=1024", "-n", "size=8192",
                  "-m", "reflink=0,rmapbt=0,finobt=0,inobtcount=0")  # these reserve whole runs of blocks
    image.mount()
    os.chdir(image.mnt)
    put("linked", b"many names\n")
    fragment_free_space(image.mnt, 1024)
    names("pieces", "linked", [b"piece %04d" % n for n in range(900)])
    os.sync()
    listing = subprocess.run(["xfs_bmap", "pieces"], check=True, capture_output=True, text=True).stdout
    if listing.count("\n") < 20:
        raise SystemExit(f"directory is not fragmented:\n{listing}")
    image.umount()
    image.record()
    image.publish()


def v4():
    copied_variant("v4", "24M", 4096, "-m", "crc=0")


def v4_small_blocks():
    """The oldest shape mkfs.xfs still makes: 512-byte blocks, no file types in directories."""
    copied_variant("v4-512", "54M", 512, "-m", "crc=0", "-n", "ftype=0", "-i", "size=256,projid32bit=0",
                   "-d", "agcount=3", node_names=4000, attributes=600)


def ci():
    """ASCII case-insensitive names."""
    copied_variant("ci", "24M", 4096, "-n", "version=ci")


def dirty():
    """One filesystem caught twice: frozen while mounted, and after a crash."""
    image = Image("dirty", "20M")
    image.mount()
    os.chdir(image.mnt)
    put("settled", b"on disk\n")
    run("fsfreeze", "-f", image.mnt)
    run("cp", "--sparse=always", image.path, f"{WORK}/frozen.img")
    run("fsfreeze", "-u", image.mnt)
    for n in range(20):
        put(f"unsettled-{n}", b"in the log\n")
    run("xfs_io", "-x", "-c", "shutdown -f", image.mnt)
    image.umount()
    image.publish()
    image.publish(source=f"{WORK}/frozen.img", suffix="-frozen")


VARIANTS = {
    "v5": v5, "v5-1k": v5_small_blocks, "v5-old": v5_old, "v5-new": v5_new,
    "v5-fragmented": v5_fragmented, "v4": v4, "v4-512": v4_small_blocks, "ci": ci, "dirty": dirty,
}

if __name__ == "__main__":
    os.makedirs(WORK, exist_ok=True)
    wanted = sys.argv[1:] or list(VARIANTS)
    if unknown := set(wanted) - set(VARIANTS):
        raise SystemExit(f"unknown variants: {', '.join(sorted(unknown))}")
    # One process per variant: they share nothing but the machine.
    if len(wanted) == 1:
        VARIANTS[wanted[0]]()
    else:
        jobs = {name: subprocess.Popen([sys.executable, "-I", __file__, name]) for name in wanted}
        failed = [name for name, job in jobs.items() if job.wait()]
        if failed:
            raise SystemExit(f"failed: {', '.join(failed)}")
