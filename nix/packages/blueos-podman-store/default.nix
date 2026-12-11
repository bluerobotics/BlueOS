# Turn `docker save` archives into a squashfs holding a Podman image store, so
# a flashed card mounts its images instead of unpacking 1.3GB of layers first.
#
# BlueOS's guest deployment runs inside containers, so the layers have to reach
# a container runtime one way or another. Podman can read a store it did not
# write, through `additionalimagestores` in storage.conf: the paths are added as
# read-only lower layers, and a later pull or load of an image whose layers are
# already there reuses them instead of extracting anything.
#
# The store is a single squashfs file rather than a directory because /nix/store
# canonicalises modes and drops xattrs, and an overlay2 layer needs both: an
# image's setuid binaries and its opaque directories are part of its contents.
# Mounting a file sidesteps that entirely, and the card carries one artefact
# instead of a 1.5GB expanded tree.
#
# Nothing here needs privileges or a VM. synth-store.sh runs under fakeroot,
# which fakes mknod and the mode bits at the libc boundary, and the opaque
# xattr -- which needs CAP_SYS_ADMIN and so cannot be set at all in a sandbox --
# is injected by gensquashfs from a list instead.
{
  lib,
  stdenv,
  coreutils,
  fakeroot,
  findutils,
  gawk,
  gnutar,
  gzip,
  jq,
  squashfs-tools-ng,
  util-linux,
  zstd,
  # Each entry is `{ image, archive }`, where `archive` is the fixed-output
  # derivation a `docker save` produced and `image` is the `repository:tag` it
  # carries. The tag is recorded next to the store rather than inside it: a name
  # written into a read-only store would be listed a second time next to the
  # writable one the boot script creates.
  images,
}:

let
  inherit (lib) concatMapStringsSep;

  imageArgs = concatMapStringsSep "\n" (i: "${i.archive} ${i.image}") images;

in
stdenv.mkDerivation {
  pname = "blueos-podman-store";
  version = "1";

  nativeBuildInputs = [
    coreutils
    fakeroot
    findutils
    gawk
    gnutar
    gzip
    jq
    squashfs-tools-ng
    util-linux
    zstd
  ];

  # The archives have to be referenced from the script for the sandbox to mount
  # them; a bare attribute is only a string to Nix.
  inherit imageArgs;

  buildCommand = ''
    mkdir -p $out

    # HOME has to exist because tar and fakeroot both consult it, and a sandbox
    # has no passwd entry to derive it from.
    export HOME=$TMPDIR/home
    mkdir -p "$HOME"

    # One fakeroot session for the whole build: the fake modes and owners live
    # in its in-memory database, so gensquashfs would see the real values if it
    # ran in a second one.
    #
    # A failure inside this heredoc would otherwise report nothing but an exit
    # status, so the script runs with a trace and the log names the failing step.
    fakeroot -- bash -x ${./synth-store.sh} \
      "$TMPDIR/store" $out/store.sqfs "$TMPDIR" <<'IMAGES'
    ${imageArgs}
    IMAGES

    # A store that unpacked to nothing would still pack to a valid squashfs and
    # would then be invisible to podman, so refuse to ship one.
    test -s $out/store.sqfs.tags
    test "$(grep -c . $out/store.sqfs.tags)" -eq "$(printf '%s' ${toString (lib.length images)})"
  '';

  meta = {
    description = "Podman image store with the BlueOS images already unpacked";
    platforms = lib.platforms.linux;
  };
}
