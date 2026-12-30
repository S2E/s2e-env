#!/bin/sh

# This script verifies that the generated POVs actually work.

set -xe

ENV_DIR="{{ env_dir }}"
INSTALL_DIR="$ENV_DIR/install"
TARGET="{{ target.path }}"
GUEST_TOOLS32="${ENV_DIR}/install/bin/guest-tools32"

# POVs are Linux binaries, so run this script in the container that s2e build
# uses for the guest tools. S2E has its own Podman machine, named s2e.
if [ "$(uname)" = "Darwin" ]; then
    PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
    exec podman --connection s2e run --platform linux/amd64 --rm \
        -v "$ENV_DIR:$ENV_DIR" -v "$TARGET:$TARGET:ro" \
        -w "$PROJECT_DIR" s2e-build-env-tools "./$(basename "$0")"
fi

CFLAGS="-L${GUEST_TOOLS32}/lib -I${ENV_DIR}/source/s2e/guest/linux/include"

for v in s2e-last/*.c; do
    echo "======= CHECKING POV $v ======="
    DIR="$(dirname $v)"
    POV="$(basename $v .c)"
    gcc -O0 -g -m32 -o "$DIR/$POV" $CFLAGS "$v" -lpov -lcgc
    $GUEST_TOOLS32/povtest "--pov=$DIR/${POV}" -- $GUEST_TOOLS32/cgcload "$TARGET"
done
