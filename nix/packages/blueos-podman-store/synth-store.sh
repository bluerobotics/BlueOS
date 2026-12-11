#!/usr/bin/env bash
# Populate a Podman (containers/storage, overlay driver) image store from
# `docker save` archives, then pack it into a squashfs.
#
# Read stdin as lines of "<archive> <repository:tag>", each archive being the
# output of `docker save <repository:tag>`.
#
# What this reproduces, taken from go.podman.io/storage v1.65.1 (the version
# podman 6.2.1 vendors):
#
#   overlay/<chainid>/diff/       unpacked layer contents
#   overlay/<chainid>/link        a 26-character link id
#   overlay/<chainid>/lower       "l/<link>:l/<link>", uppermost first
#   overlay/l/<linkid>            symlink to ../<chainid>/diff
#   overlay-layers/layers.json    the layer records
#   overlay-layers/layers.lock    empty; the RO store cannot create it
#   overlay-images/<imageid>/     the config and manifest blobs
#   overlay-images/images.json    the image records
#   overlay-images/images.lock    empty, for the same reason
#
# The chain id is digest.Canonical.FromString(parent + "+" + diffid), from
# containers/image's layerID(); a first layer's chain id is its own diff id.
# `lower` names the parent by its *link* id, which the driver resolves through
# overlay/l/ rather than by layer id.
#
# Whiteouts are the part a plain tar extraction gets wrong:
#
#   .wh.<name>       a later layer deletes <name>  -> mode-0 char device 0:0
#   .wh..wh..opq     this directory is opaque      -> trusted.overlay.opaque=y
#
# Neither can be produced without privileges: mknod needs CAP_MKNOD and the
# xattr needs CAP_SYS_ADMIN. This runs under fakeroot, which fakes mknod at the
# libc boundary, and hands the opaque marks to gensquashfs instead. gensquashfs
# therefore has to run in the same fakeroot session, or it would stat the real
# directories and see no device nodes.
#
# The store ships its images *unnamed*. A name added at boot by `podman tag` is
# written to the writable store, and a name shipped here would then be listed a
# second time in `podman images` and in the version chooser's list.
set -euo pipefail

store=${1:?usage: synth-store.sh <store-dir> <output.sqfs> <work-dir>}
out=${2:?usage: synth-store.sh <store-dir> <output.sqfs> <work-dir>}
work=${3:?usage: synth-store.sh <store-dir> <output.sqfs> <work-dir>}

layers_dir=$store/overlay-layers
images_dir=$store/overlay-images
links_dir=$store/overlay/l
mkdir -p "$store/overlay" "$layers_dir" "$images_dir" "$links_dir"

layer_lines=$work/layers.jsonl
image_lines=$work/images.jsonl
tag_lines=$work/tags
xattrs=$work/xattrs
: > "$layer_lines"
: > "$image_lines"
: > "$tag_lines"
: > "$xattrs"

# The store is mounted read-only, so a missing lock file cannot be created the
# way GetROLockFile would.
: > "$layers_dir/layers.lock"
: > "$images_dir/images.lock"

sha() { sha256sum | cut -d' ' -f1; }

# Podman qualifies an unqualified name with localhost/, so a tag created from
# "bluerobotics/blueos-core" lands in the store as
# "localhost/bluerobotics/blueos-core". That is a different repository from the
# docker.io/... one the archive is named with, and BlueOS lists versions by
# repository, so the two would appear as separate images. Archives carry fully
# qualified names, and everything downstream uses those.
qualify() {
  case $1 in
    */*) first=${1%%/*}
         case $first in
           *.*|*:*|localhost) printf '%s' "$1" ;;
           *) printf 'docker.io/%s' "$1" ;;
         esac ;;
    *) printf 'docker.io/library/%s' "$1" ;;
  esac
}

# containers/storage names a big-data file after its key when that is already a
# safe filename, and base64-encodes it with a "=" prefix otherwise
# (store.go: makeBigDataBaseName).
big_data_name() {
  case $1 in
    *[!0-9a-z.]*) printf '=%s' "$(printf '%s' "$1" | base64 -w0)" ;;
    *) printf '%s' "$1" ;;
  esac
}

unpack_layer() {
  case $(head -c2 "$1" | od -An -tx1 | tr -d ' \n') in
    1f8b) gzip -dc "$1" ;;
    28b5) zstd -dc "$1" ;;
    *) cat "$1" ;;
  esac
}

scratch=$work/unpack
layer_tar=$work/layer.tar

while read -r archive reference; do
  [ -n "${archive:-}" ] || continue

  rm -rf "$scratch"
  mkdir -p "$scratch"
  tar -xf "$archive" -C "$scratch"

  while read -r entry; do
    config=$(jq -r '.Config' <<< "$entry")

    # The image id is the digest of its config blob, which is what
    # containers/storage records it as.
    image_id=$(sha < "$scratch/$config")
    image_dir=$images_dir/$image_id
    mkdir -p "$image_dir"
    cp "$scratch/$config" "$image_dir/$(big_data_name "sha256:$image_id")"

    layer_digests=()
    parent=""
    lowers=""
    while read -r layer_path; do
      # A diff id is the digest of the layer's *uncompressed* tar, which is not
      # the same as the blob's digest when the archive stored it compressed.
      unpack_layer "$scratch/$layer_path" > "$layer_tar"
      diffid=$(sha < "$layer_tar")

      if [ -z "$parent" ]; then
        chainid=$diffid
      else
        chainid=$(printf '%s+%s' "$parent" "$diffid" | sha)
      fi

      layer_dir=$store/overlay/$chainid
      mkdir -p "$layer_dir/diff"
      tar -xf "$layer_tar" -C "$layer_dir/diff" --numeric-owner

      # Opaque directories describe their own contents, so they are handled
      # before the whiteouts of the same layer drop their marker files.
      while IFS= read -r -d '' opq; do
        printf '# file: /%s\ntrusted.overlay.opaque="y"\n' "${opq#"$store"/}" >> "$xattrs"
        rm -f "$opq"
      done < <(find "$layer_dir/diff" -name '.wh..wh..opq' -print0)

      while IFS= read -r -d '' wh; do
        rm -f "$wh"
        mknod -m 0 "$(dirname "$wh")/$(basename "$wh" | sed 's/^\.wh\.//')" c 0 0
      done < <(find "$layer_dir/diff" -name '.wh.*' -print0)

      linkid=$(printf 'link %s' "$chainid" | sha | cut -c1-26 | tr 'a-f' 'A-F')
      printf '%s' "$linkid" > "$layer_dir/link"
      ln -sfn "../$chainid/diff" "$links_dir/$linkid"

      # The lowers of this layer are its parent and everything below it, so the
      # list is the parent's link followed by the parent's own lowers. Reading
      # the parent's file at this point is only correct because the parent was
      # written on the previous iteration, so the file already holds the full
      # chain below it.
      if [ -n "$parent" ]; then
        lowers="l/$(cat "$store/overlay/$parent/link")"
        [ ! -f "$store/overlay/$parent/lower" ] || lowers="$lowers:$(cat "$store/overlay/$parent/lower")"
        printf '%s' "$lowers" > "$layer_dir/lower"
      fi

      size=$(find "$layer_dir/diff" -type f -printf '%s\n' | awk '{s+=$1} END {print s+0}')
      jq -cn \
        --arg id "$chainid" --arg parent "$parent" --arg diffid "$diffid" --argjson size "$size" '
        {id: $id, created: "1970-01-01T00:00:00Z",
         "compressed-diff-digest": ("sha256:" + $diffid), "compressed-size": $size,
         "diff-digest": ("sha256:" + $diffid), "diff-size": $size}
        + if $parent == "" then {} else {parent: $parent} end' >> "$layer_lines"

      # Uppermost first, which is the order the driver passes to the mount.
      parent=$chainid
      layer_digests+=("$chainid")
    done < <(jq -r '.Layers[]' <<< "$entry")

    # Present so `podman inspect` can report a digest for the tag. The layers
    # are stored uncompressed, so they are described as such.
    jq -cn \
      --arg image_id "$image_id" \
      --argjson config_size "$(stat -c %s "$scratch/$config")" \
      --argjson digests "$(printf '%s\n' "${layer_digests[@]}" | jq -R . | jq -sc .)" '
      {schemaVersion: 2,
       mediaType: "application/vnd.oci.image.manifest.v1+json",
       config: {mediaType: "application/vnd.oci.image.config.v1+json",
                size: $config_size, digest: ("sha256:" + $image_id)},
       layers: [$digests[] | {mediaType: "application/vnd.oci.image.layer.v1.tar",
                              size: -1, digest: ("sha256:" + .)}]}' > "$work/manifest"

    manifest_sha=$(sha < "$work/manifest")
    manifest_size=$(stat -c %s "$work/manifest")
    # `manifest` is already a safe key, so its file name is the key itself.
    for key in manifest "manifest-sha256:$manifest_sha"; do
      cp "$work/manifest" "$image_dir/$(big_data_name "$key")"
    done

    printf '%s %s\n' "$image_id" "$(qualify "$reference")" >> "$tag_lines"

    # The name goes into the record itself. `podman tag` would instead copy the
    # record into the writable store, and that copy resolves its layers against
    # the writable store alone, which has none of them: the image lists but
    # cannot run. A name written here is honoured by the read-only store as is,
    # so nothing has to be tagged at boot.
    #
    # The core image also answers to `:factory`, the rollback target the version
    # chooser falls back to, for the same reason: naming it here keeps it
    # readable instead of forcing a copy.
    qualified=$(qualify "$reference")
    names="$qualified"
    case "$qualified" in
      */blueos-core:*) names="$qualified ${qualified%:*}:factory" ;;
    esac

    jq -cn \
      --arg id "$image_id" \
      --arg digest "sha256:$manifest_sha" \
      --arg top "$parent" \
      --arg config_key "sha256:$image_id" \
      --arg manifest_key "manifest-sha256:$manifest_sha" \
      --argjson config_size "$(stat -c %s "$scratch/$config")" \
      --argjson manifest_size "$manifest_size" \
      --arg names "$names" '
      {id: $id, created: "1970-01-01T00:00:00Z", digest: $digest, layer: $top, metadata: "{}",
       names: ($names | split(" ")),
       "big-data-names": [$config_key, $manifest_key, "manifest"],
       "big-data-sizes": {($config_key): $config_size, ($manifest_key): $manifest_size,
                          manifest: $manifest_size},
       "big-data-digests": {($config_key): ("sha256:" + $id), ($manifest_key): $digest,
                            manifest: $digest}}' >> "$image_lines"
  done < <(jq -c '.[]' "$scratch/manifest.json")

  rm -rf "$scratch"
done

jq -s . "$layer_lines" > "$layers_dir/layers.json"
jq -s . "$image_lines" > "$images_dir/images.json"
cp "$tag_lines" "$out.tags"

# Progress goes to stdout, one line per file; errors go to stderr. Silencing
# the former keeps a 30k-file build from burying the rest of the log, and
# leaves the latter visible, which matters because -q hides both.
gensquashfs -f -D "$store" -c zstd -A "$xattrs" "$out" > /dev/null
