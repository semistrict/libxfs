# libxfs

Reads XFS filesystems from userspace, without mounting them.
Written in [Blood](https://github.com/anomalyco/blood).

It reads version 4 and 5 filesystems from an image file, a block device, or shared memory, and it never writes.
Images are treated as hostile: a damaged or crafted one ends in an error, not a crash.

## Try it

`./blood` runs the compiler version this repository pins and installs it if it's missing.
Building needs Clang 16 or newer.

```sh
./blood build xfsread.main -o xfsread

./xfsread info disk.img
./xfsread ls -l disk.img /etc
./xfsread stat disk.img /etc/hostname
./xfsread cat disk.img /etc/hostname
```

## Use it from Blood

```blood
let fs = libxfs.Filesystem.open(libxfs.Device.open("disk.img")?, libxfs.Options {})?
defer libxfs.Filesystem.close(move fs)?

let inode = fs.resolve("/etc/hostname", .Follow)?
let file = fs.open_file(inode)?
let data = std.bytes.Bytes.new()
let len = fs.read_at(mut file, 0, inode.size, mut data)?
```

| To | Call |
|---|---|
| find a file | `fs.resolve(path, .Follow)`, `fs.root()`, `fs.inode(number)` |
| list a directory | `fs.list(inode)`, or `fs.open_directory(inode)` and `fs.next_entry(mut directory)` for one entry at a time |
| look up one name | `fs.find(mut directory, name)` |
| read a file | `fs.open_file(inode)`, then `fs.read_at(mut file, at, len, mut into)` |
| find a file's bytes on the device | `fs.segment(mut file, at)` |
| read a symbolic link | `fs.read_link(inode)` |
| read extended attributes | `fs.attributes(inode)`, `fs.attribute(inode, space, name)` |

The library needs only Blood's file service (`std.sys.Fs`).
The command-line tool is a separate package in `cli/`.

## What it doesn't read

- **Realtime files:** `stat` works.
  Reading the contents fails with `Unsupported`.
- **The log:** it isn't replayed.
  A filesystem that is mounted, crashed, or keeps its log on another device fails to open with `LogNotClean`.
  `Options { any_log: true }`, or `--any-log`, reads it as it is on the device.
- **Filesystems marked as needing repair,** and incompatible features newer than Linux 7.4, are refused.

Quotas, free space and the reverse mapping are ignored.
Parent pointers aren't listed among a file's attributes.

## Next to a live kernel

A filesystem can be read while a kernel has it mounted, including through shared memory such as a DAX window: `libxfs.Device.from_map(map, start)`.

- **Freeze it first** (`fsfreeze -f`) and open it with `any_log`.
  Freezing puts all metadata in place, but the log still doesn't say so.
  Everything then matches what the kernel shows.
- **Without a freeze** you get some recent state: files can be missing, outdated, or fail with `Corrupt`.
  A block that fails its checksum is read again a few times, in case it was being written just then.
  Version 4 has no checksums to notice that with.
- **Nothing is cached** except the superblock.
  An `Inode`, `File` or `Directory` describes the moment it was opened, so get a new one to see changes.
  `fs.segment` gives device offsets for mapping file data directly, and they hold only until the kernel moves or frees those blocks.

## Develop

```sh
./blood check
./blood lint
./blood test --release
sudo tests/live.py ./xfsread   # Linux: compares with the kernel on a filesystem in use
fuzz/run.sh 60                 # looks for damage that breaks the reader, for 60 seconds
```

`fixtures/` holds small images together with what Linux said was in them, or `mkfs.xfs` for the kinds Linux no longer mounts.
`fixtures/make.sh` rebuilds them and needs Docker.
`blood test` doesn't.

`fuzz/` damages those images and reads them.
Its tests do so at random.
`fuzz/run.sh` lets libFuzzer steer by code coverage and needs a Clang that has it.
An input is a list of changes to single numbers in the metadata, with checksums made right again, so nearly every attempt gets past the first checks.
Inputs that trap the reader, or make it break a promise, end up in `fuzz/crashes/`.
To see one again:

```sh
fuzz/build.sh fuzzer && zstd -d fixtures/v5.img.zst -o v5.img
FUZZ_IMAGE=v5.img ./fuzzer fuzz/crashes/v5/crash-...
```

Blood is pre-alpha and changes without backward compatibility.
