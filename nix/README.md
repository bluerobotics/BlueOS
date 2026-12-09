# BlueOS on NixOS

NixOS support for BlueOS on Raspberry Pis 4 and 5.

The revision and build date come from the flake's own git metadata (`self.rev`, `self.lastModifiedDate`), while `version` and `channel` in `nix/version.nix` are literals, because a flake cannot read its own tags. They should be bumped as part of cutting a release.

## Module layout

`nix/modules/blueos` holds one deployment per file, on top of two shared halves:

- `options.nix` has the options both deployments need, and `host.nix` the OS settings both need: network stack, udev rules, the directories the container binds, kernel modules and sysctls.
- `native.nix` runs BlueOS from systemd, one unit per service. It adds the `blueos-core` package and the release metadata.
- `guest.nix` runs BlueOS in Podman behind `blueos-bootstrap`, and adds the image tag and the units that mount the image store and create and start that container.

Only `native.nix` is exported as `nixosModules.default`, since the guest deployment is a whole image rather than something to add to an existing system.

## Developing

The devshell carries the toolchain for both halves: `bun` and `nodejs` for the frontend, `uv` and `python311` for the Python services, and `cargo` and `rustc` for the Rust packages.

```fish
nix develop
```

Packages are built by the flake:

```fish
nix build .#blueos-core
```

The flake evaluates only git-tracked files, so make sure to `git add` them.

## Building an image

`nixosConfigurations.blueos-pi4`, `blueos-pi5`, `blueos-pi4-guest` and `blueos-pi5-guest` are `aarch64-linux` systems, so building one needs either an ARM host or `binfmt` QEMU emulation on an x86_64 machine.

The two plain names run BlueOS directly from systemd; the `-guest` names run the regular BlueOS containers under Podman, which is the closer match to how a Raspbian install works.

```fish
nix build .#nixosConfigurations.blueos-pi4.config.system.build.sdImage
nix build .#nixosConfigurations.blueos-pi4-guest.config.system.build.sdImage
```

The configurations in this repository call it with no release configured, so they report the literal version and use the placeholder manifest and cache described below. That is what CI caches.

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
    # Do not override the nixpkgs input, or you'll have to rebuild a lot of packages yourself.
    blueos.url = "github:BlueRobotics/BlueOS/1.5.0";
  };

  outputs =
    { blueos, ... }:
    {
      nixosConfigurations.blueos-pi4 = blueos.nixosConfigurations.blueos-pi4-guest.extendModules {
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

Publishing lives outside this repo.

`lib.mkImage` builds the same system with a different version, manifest or cache, which is what the release repo uses:

```nix
blueos.lib.mkImage {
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

The release repo pins a BlueOS commit, tags it on its own schedule, builds the images and publishes `manifest.json`. Tagging images there rather than here keeps them off the container release cadence.

## Guest deployments

`blueos-pi4-guest` and `blueos-pi5-guest` are the same board support and the same SD image as the native ones, but the OS is NixOS while BlueOS stays a set of containers behind `blueos-bootstrap`, as on Raspbian.

That choice is deliberate. The version chooser runs inside the core container and switches versions by rewriting `startup.json` and killing `blueos-core`; if NixOS owned that container as a systemd unit, every switch would silently come back on the declared image. Owning the bootstrap container instead keeps version switching and factory reset working exactly as they do today.

What NixOS owns is the tag the bootstrap starts from. Moving a vehicle to a new BlueOS is therefore either the version chooser or a rebuild with a different tag:

```fish
nix build .#nixosConfigurations.blueos-pi4-guest.config.system.build.sdImage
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

The image seeds `/root/.config/blueos/bootstrap/startup.json` on the first boot, and from then on follows the generation: a generation change ships a different squashfs with a different BlueOS image, so the tag the bootstrap starts is moved with it. Between generations the version chooser still owns that tag. The core image is tagged `:factory` at boot only when the card carries archives; a store already names it `:factory` in the record.

That work is a single unit, `blueos-bootstrap`, mirroring what `install/install.sh` does in sequence: load or pull what is missing, tag `:factory`, `podman create` the bootstrap container if it does not already exist, then `podman start` it. Unlike the bootstrap container itself it does not retry: a board that powers up without a network fails the unit rather than looping until the registry answers, which is the gap to close before relying on it for a card that pulls.

The runtime is Podman, serving the Docker API on `/run/docker.sock`, which is the only interface the bootstrap and the version chooser use. `virtualisation.podman.dockerCompat` supplies a `docker` command, so nothing in BlueOS had to change.

### Factory images on the card

The guests ship both containers by default, so a card that has never seen a network still boots into a working BlueOS: `blueos-release` pins one published image, and `mkGuestImage` passes both archives to `services.blueos.container.images`. They are visible to Podman on first boot, before anything is pulled. Nothing is skipped or skipped-over: the images are simply there.

`blueos-release` is separate from the images that CI publishes, because it is a fixed-output derivation: the tag, the multi-arch digest and the archive hash all name one image, and moving it means bumping all three. That also pins a moving tag, so `master` here is one specific build rather than whatever `master` points at later. It is not a flake output, since it is a set of archives rather than a derivation and `nix flake check` rejects that under `packages`; `mkGuestImage` is the only reader. To move it:

```fish
nix build --impure --expr 'let f = builtins.getFlake (toString ./.); pkgs =
  f.inputs.nixpkgs.legacyPackages.aarch64-linux; in pkgs.dockerTools.pullImage
  { imageName = "bluerobotics/blueos-core"; finalImageTag = "master";
    imageDigest = "sha256:..."; arch = "arm64"; os = "linux";
    outputHash = pkgs.lib.fakeHash; outputHashAlgo = "sha256"; }'
```

The digest is what the tag resolves to in the multi-arch manifest, not the per-architecture digest listed inside it. Building with a stale hash reports the new one.

Use `lib.mkGuestImage { board = "4"; offline = false; }` for a card that should carry no images and pull from the registry on first boot instead.

#### The images ship unpacked, in a read-only store

`blueos-podman-store` turns those archives into a Podman image store at build time and packs it as one squashfs file. `blueos-podman-store.service` loop-mounts it read-only at `/run/blueos-store` before `podman.service` starts, and `services.blueos.container` names it in Podman's `additionalimagestores`.

That is the point of the runtime choice. Podman treats an additional store as read-only lower layers, so the images are used where they are: a card boots with **no image extraction at all**, and the writable store stays at a few hundred kilobytes holding nothing but the bootstrap container's empty upper layer. Docker has no equivalent option, which is why a Docker card had to unpack 1.5GB into `/var/lib/docker` on first boot.

Two consequences worth knowing:

- **A shipped image is deleted by untagging, not by reclaiming space.** The layers stay in the read-only store, so deleting one and letting the next boot re-tag it costs nothing. That is the deliberate trade for the offline guarantee.
- **`podman image prune` is safe.** The store is read-only, and Podman only deletes from writable stores, so prune cannot remove a shipped image. Confirmed, because `chooser.py` runs `prune` on every startup.

The store's images carry their names **in their records**, so nothing has to be tagged at boot. `podman tag` would instead copy the record into the writable store, and that copy resolves its layers only through that store, which has none of them: the image lists but cannot run. `store.sqfs.tags` is kept as a build-time check that every archive produced a record.

Names are fully qualified on purpose. Podman qualifies an unqualified name with `localhost/`, so tagging `bluerobotics/blueos-core` would create `localhost/bluerobotics/blueos-core` alongside the `docker.io/...` repository the archive carries, and BlueOS lists versions by repository.

#### What this means for the card

The store is one file. On a Pi 4 nothing is written on first boot beyond the container's own layer, so the boot does no image work, and the 89 seconds the Docker extraction cost are gone.

| | archives only | store |
|---|---|---|
| in `/nix/store` | 1433MB raw | 471MB `sqfs` |
| unpacked at boot | 1500MB | 0 |
| **on card** | **2933MB** | **471MB** |

The squashfs holds the same content as the archives, so the card gets smaller rather than larger: the archives are replaced, not joined.

`podman load` and `podman pull` still work, and reuse: a layer whose diff id is already in the read-only store is referenced rather than extracted, so loading an image the card already carries writes no layer content. `commit_version` works, since Podman records the layer diff itself rather than relying on a synthesized `tar-split.json.gz`.

## QEMU guests

Two x86_64 guests exist for end-to-end tests, sharing `nix/nixos/qemu/common.nix`:

- `blueos-guest` is a container host. BlueOS is installed as a container by the test run.
- `blueos-native` runs `services.blueos` from this checkout. It exists to catch regressions in the port.

```fish
nix build .#packages.x86_64-linux.blueos-guest-qemu
nix build .#packages.x86_64-linux.blueos-native-qemu
```

`system.build.images.qemu` runs its install step inside `vmTools.runInLinuxVM`, so building either image requires the `kvm` system feature.

`blueos-native` disables the rollback feature, since it requires nixos-hardware's Raspberry Pi modules.

## Patch policy

Patches allow the NixOS version to diverge from the Docker origin in a controlled manner.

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
