# BlueOS on NixOS

NixOS support for BlueOS on Raspberry Pis 4 and 5.

The revision and build date come from the flake's own git metadata (`self.rev`, `self.lastModifiedDate`), while `version` and `channel` in `nix/version.nix` are literals, because a flake cannot read its own tags. They should be bumped as part of cutting a release.

## Module layout

`nix/modules/blueos` holds one deployment per file, on top of two shared halves:

- `options.nix` has the options both deployments need, and `host.nix` the OS settings both need: network stack, udev rules, the directories the container binds, kernel modules and sysctls.
- `guest.nix` runs BlueOS in Podman behind `blueos-bootstrap`, and adds the image tag and the units that mount the image store and create and start that container.
- `native.nix` runs BlueOS from systemd, one unit per service. It adds the `blueos-core` package and the release metadata.

Only `native.nix` is exported as `nixosModules.default`, since the guest deployment is a whole image rather than something to add to an existing system.

## Developing

The devshell carries `bun` and `nodejs` for the frontend, and `uv` and `python311` for the Python services. External Rust packages are built by Nix and do not need a toolchain in the shell.

```fish
nix develop
```

Packages are built by the flake:

```fish
nix build .#blueos-core
```

The flake evaluates only git-tracked files, so make sure to `git add` them.

## Building an image

`nixosConfigurations.blueos-pi4`, `blueos-pi5`, `blueos-pi4-preview`, and `blueos-pi5-preview` are `aarch64-linux` systems, so building one needs either an ARM host or `binfmt` QEMU emulation on an x86_64 machine.

The plain names run the regular BlueOS containers under Podman, which is how a Raspbian install works. The `-preview` names run BlueOS directly from systemd.

```fish
nix build .#nixosConfigurations.blueos-pi4.config.system.build.sdImage
nix build .#nixosConfigurations.blueos-pi4-preview.config.system.build.sdImage
```

The `-preview` configurations call `mkNativeImage` with no release configured, so they report the literal version and use the placeholder manifest and cache described below. CI caches every configuration.

### Custom deployment via flakes

You can import BlueOS as a flake input and use `extendModules` to customize your installation. For example:

```nix
{
  # Placeholder: both point at personal infrastructure and have to be replaced
  # with BlueRobotics-owned endpoints before this is usable by anyone else.
  nixConfig = {
    extra-substituters = [ "https://cache.eric.dev.br" ];
    extra-trusted-public-keys = [
      "cache.eric.dev.br-1:szEyq5LCjxDCUHYSRaSFU5HdHmR7QlT+FRG3tB9QtpE="
    ];
  };
  
  inputs = {
    # Do not override blueos's nixpkgs input, or you'll have to rebuild a lot of packages yourself.
    blueos.url = "github:BlueRobotics/BlueOS/1.5.0";
  };

  outputs =
    { blueos, ... }:
    {
      nixosConfigurations.blueos-pi4 = blueos.nixosConfigurations.blueos-pi4.extendModules {
        modules = [
          (
            { pkgs, ... }:
            {
              environment.systemPackages = [
                pkgs.kitty.terminfo
              ];
            }
          )
        ];
      };
    };
}
```

Then you can build your own SD image, or deploy to an existing Raspberry Pi via SSH with `nixos-rebuild` or similar tools.

## Releases

Publishing lives outside this repo. The images a release publishes are the guest images, `blueos-pi4` and `blueos-pi5`. `lib.mkGuestImage` builds one from a pinned commit with its own container tag and cache:

```nix
blueos.lib.mkGuestImage {
  board = "4";
  tag = "1.5.0";
  cache = {
    host = "https://cache.example.com";
    publicKey = "cache.example.com-1:...";
  };
}
```

The release repo pins a BlueOS commit, selects that tag, builds the images and publishes them. `tag` is the BlueOS the bootstrap starts from. It has to match the archives on the card; another tag drops the archives and the card pulls that tag on first boot.

`lib.mkNativeImage` builds a preview image, `blueos-pi4-preview` or `blueos-pi5-preview`, where BlueOS runs from systemd. A preview release is a NixOS generation, so it takes a version, a channel, and a manifest:

```nix
blueos.lib.mkNativeImage {
  board = "4";
  version = "1.5.0";
  channel = "stable";
  manifestUrl = "https://releases.example.com/blueos/manifest.json";
  cache = {
    host = "https://cache.example.com";
    publicKey = "cache.example.com-1:...";
  };
}
```

The release repo tags that generation on its own schedule and publishes `manifest.json`. Tagging preview images there keeps them off the container release cadence.

## Guest deployments

`blueos-pi4` and `blueos-pi5` are the default images. The OS is NixOS and BlueOS stays a set of containers behind `blueos-bootstrap`, as on Raspbian. `blueos-pi4-preview` and `blueos-pi5-preview`, on the other hand, share the board support and the SD image, but run BlueOS directly from systemd.

What NixOS owns is the tag that the factory bootstrap starts from. Moving a vehicle to a new BlueOS is therefore either the version chooser or a rebuild with a different tag:

```fish
nix build .#nixosConfigurations.blueos-pi4.config.system.build.sdImage
```

```nix
blueos.lib.mkGuestImage {
  board = "4";
  tag = "1.4.7";
  cache = {
    host = "https://cache.example.com";
    publicKey = "cache.example.com-1:...";
  };
}
```

The image seeds `/root/.config/blueos/bootstrap/startup.json` on the first boot, and from then on follows the generation: a generation change ships a different squashfs with a different BlueOS image, so the tag the bootstrap starts is moved with it on the next boot. Between generations, the version chooser still owns that tag. The core image is tagged `:factory` at boot only when the card carries archives; a store already names it `:factory` in the record.

That work is a single unit, `blueos-bootstrap`, mirroring what `install/install.sh` does in sequence: load or pull what is missing, tag `:factory`, `podman create` the bootstrap container if it does not already exist, then `podman start` it. Unlike the bootstrap container itself, it does not retry: a board that powers up without a network fails the unit rather than looping until the registry answers.

The runtime is Podman, serving the Docker API on `/run/docker.sock` via socket compatibility, which is the only interface that the bootstrap and the version chooser use.

### Factory images on the card

The guests ship both containers by default, so a card that has never seen a network still boots into a working BlueOS: `blueos-release` pins one published image, and `mkGuestImage` passes both archives to `services.blueos.container.images`. They are visible to Podman on first boot, before anything is pulled.

`blueos-release` is separate from the images that CI publishes, because it is a fixed-output derivation: the tag, the multi-arch digest, and the archive hash all name one image, and moving it means bumping all three. That also pins a moving tag, so `master` here is one specific build rather than whatever `master` points at later. It is not a flake output, since it is a set of archives rather than a derivation and `nix flake check` rejects that under `packages`; `mkGuestImage` is the only reader.

To move it:

```fish
nix build --impure --expr 'let f = builtins.getFlake (toString ./.); pkgs =
  f.inputs.nixpkgs.legacyPackages.aarch64-linux; in pkgs.dockerTools.pullImage
  { imageName = "bluerobotics/blueos-core"; finalImageTag = "master";
    imageDigest = "sha256:..."; arch = "arm64"; os = "linux";
    outputHash = pkgs.lib.fakeHash; outputHashAlgo = "sha256"; }'
```

The digest is what the tag resolves to in the multi-arch manifest. Building with a stale hash reports the new one.

Use `lib.mkGuestImage { board = "4"; offline = false; }` for a card that should carry no images and pull from the registry on first boot instead.

#### The images ship unpacked, in a read-only store

`blueos-podman-store` turns those archives into a Podman image store at build time and packs it as one squashfs file. `blueos-podman-store.service` loop-mounts it read-only at `/run/blueos-store` before `podman.service` starts, and `services.blueos.container` names it in Podman's `additionalimagestores`.

Podman treats an additional store as read-only lower layers, so a card boots with no image extraction at all, and the writable store stays at a few hundred kilobytes holding nothing but the bootstrap container's empty upper layer.

Two consequences worth knowing:

- **A shipped image is deleted by untagging, not by reclaiming space.** The layers stay in the read-only store, so deleting one and letting the next boot re-tag it costs nothing.
- **`podman image prune` is safe.** The store is read-only, and Podman only deletes from writable stores, so prune cannot remove a shipped image.

`podman load` and `podman pull` still work, and reuse: a layer whose diff id is already in the read-only store is referenced rather than extracted, so loading an image the card already carries writes no layer content. `commit_version` works, since Podman records the layer diff itself rather than relying on a synthesized `tar-split.json.gz`.

### A generation change switches the image on the next boot

`blueos-startup-json` rewrites `/root/.config/blueos/bootstrap/startup.json` when the generation changes, setting `.core.image` and `.core.tag` to the image that this generation ships. The container that is already running stays up: it holds the previous squashfs open, and replacing that mount is refused, so the new store comes in on the next boot. That boot is when `blueos-bootstrap` deletes `blueos-core` and creates it from the rewritten tag. Until the next generation, the version chooser still owns the tag.

Keeping the previous tag would start an image the new store does not carry. Retargeting avoids the following classes of bugs:

- **Reused layers would have no bytes of their own.** A `podman pull`, a `podman load`, or a `commit_version` leaves parent layers in the read-only store. The writable store keeps the image record and, for a commit, the new diff. Once the squashfs is replaced, those parents are gone. `podman image inspect` still succeeds, because it reads the record, and the container then fails to mount.
- **A writable record would shadow the new name.** Podman searches the writable store first. A record there for the same `repository:tag` resolves, and the start fails on layers that belonged to the previous store. The image under that name in the new store is never used.
- **The old container would be parented on the old image.** Its writable layer names layers in the previous store, and Podman refuses to start it once those layers are gone. Creating `blueos-core` again from the generation's tag parents it on layers the mounted store still has.

`:factory` follows the same record. It is a second name on the image in the read-only store, so on that boot it means the image this generation ships. A start that fails falls back to it and still comes up on this generation.

## QEMU guests

Two x86_64 guests exist for end-to-end tests, sharing `nix/nixos/qemu/common.nix`:

- `blueos-qemu-guest` is a container host. BlueOS is installed as a container by the test run.
- `blueos-qemu-native` runs `services.blueos` from this checkout. It exists to catch regressions in the port.

```fish
nix build .#packages.x86_64-linux.blueos-qemu-guest
nix build .#packages.x86_64-linux.blueos-qemu-native
```

`system.build.images.qemu` runs its install step inside `vmTools.runInLinuxVM`, so building either image requires the `kvm` system feature.

`blueos-qemu-native` disables the rollback feature, since it requires nixos-hardware's Raspberry Pi modules.

## Patch policy

Patches allow the NixOS native version to diverge from the origin in a controlled manner.

Every patch has to fall into exactly one of these buckets:

- **Never upstream.** The change is wrong for the container image. Each of these needs a comment in the patch itself saying so and why, so it does not get proposed again.
- **Permanently carried.** A feature this flake needs that the main repo will not take, or has not taken yet.

The patches currently carried:

| Patch | Bucket | Why |
| --- | --- | --- |
| `blueos-core/cable-guy-dhcpcd.patch` | Never upstream | A `dhcpcd` daemon already owns the interface on Bookworm and Bullseye; the one-shot client would regress the inherited `DHCPCD` handler. |
| `blueos-core/helper-nixos-factory-mode.patch` | Never upstream | Skips the factory-mode probe, which asks the container version chooser for a `factory` tag. Generations have no such concept, so the probe would always fail. |
| `blueos-core/helper-nginx-paths.patch` | Permanently carried | Points helper at this flake's nginx pid file, extension directory and config. |

A patch that upstream merges must be deleted in the same commit that notices it.

## Known gaps

- **No RPi3 support.** A Navigator cannot be used on a Pi3, the hat expects a pinout the board does not have.
- **Log rotation.** BlueOS removed the `log_zipper` service without a replacement. `/var/logs/blueos` now grows until `nix.gc` removes an old generation.
- **Navigator EEPROM.** The EEPROM endpoints read `/sys/bus/i2c/devices/0-0050/eeprom`, which only exists when the `navigator-eeprom` device tree overlay is loaded. The Pi 4 image loads it, but the Pi 5 board script does not, so those endpoints report `EEPROM_NOT_FOUND` there.
