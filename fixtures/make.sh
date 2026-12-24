#!/bin/sh
# Rebuilds the test images: `fixtures/make.sh [VARIANT...]` (all of them by default).
#
# Needs Docker with privileged containers, because the images are filled and read back by the
# container host's own XFS driver. `blood test` only reads the results and needs no Docker.
set -eu
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
docker build -q -t libxfs-fixtures - >/dev/null <<'DOCKERFILE'
# Alpine's mkfs.xfs crashes when it copies a tree into an image, and older ones cannot do it.
FROM debian:sid-slim
RUN apt-get update -qq && apt-get install -yqq --no-install-recommends xfsprogs python3 zstd
DOCKERFILE
# `--init` and `unshare` keep our mounts out of process 1's namespace. OrbStack copies the mounts it
# finds there soon after a container starts, and a copied mount is never really unmounted.
exec docker run --rm --init --privileged -v "$here:/fixtures" libxfs-fixtures \
  unshare --mount --propagation private python3 -I /fixtures/make.py "$@"
