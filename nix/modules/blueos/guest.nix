# BlueOS running in Podman on a NixOS host: the container layout install.sh
# produces on Raspbian, with NixOS owning the operating system underneath.
#
# Only the bootstrap container is NixOS's business, and only its creation. That
# container is the same one install.sh creates: it reads startup.json and runs
# blueos-core itself, so the version chooser and the factory reset keep working
# by rewriting that file and restarting the container, exactly as on Raspbian.
#
# That is also why this does not use virtualisation.oci-containers, which removes
# and re-creates its container on every start. The version chooser switches
# bootstrap by renaming the container to bootstrap-backup and creating a new one
# under the old name, and remove-and-run on boot would silently undo that. This
# mirrors install.sh instead: `podman create` once, `podman start` every boot.
#
# Podman rather than Docker because of the image store. `additionalimagestores`
# lets a read-only store be added as lower layers, so the images a card carries
# are never unpacked: the squashfs is mounted and its layers are used in place.
# A pull or load of an image already in that store reuses those layers instead
# of extracting them, and the writable store stays at a few hundred kilobytes.
# Docker has no such option, so on Docker every card has to unpack the whole
# store once into /var/lib/docker, which is most of a three-minute first boot.
#
# Podman serves the Docker API on the same /run/docker.sock, and the version
# chooser and bootstrap only ever speak that API, so the BlueOS side of this is
# unchanged.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.blueos;
  inherit (lib)
    mkDefault
    mkIf
    ;

  podman = config.virtualisation.podman.package;

  container = "blueos-bootstrap";

  # Podman qualifies an unqualified name with localhost/, so tagging with
  # "bluerobotics/blueos-core" would create localhost/bluerobotics/blueos-core
  # next to the docker.io/... name the store's images carry, and BlueOS would
  # list the same version twice under two repositories. Everything here names
  # the repository the way the archive does.
  qualify =
    name:
    let
      head = lib.head (lib.splitString "/" name);
    in
    if lib.hasInfix "/" name then
      (
        if lib.hasInfix "." head || lib.hasInfix ":" head || head == "localhost" then
          name
        else
          "docker.io/${name}"
      )
    else
      "docker.io/library/${name}";

  coreRepository = qualify cfg.container.coreImage;
  bootstrapRepository = qualify cfg.container.bootstrapImage;

  core = "${coreRepository}:${cfg.container.tag}";
  bootstrap = "${bootstrapRepository}:${cfg.container.tag}";
  factory = "${coreRepository}:factory";

  # The seed names the repository the bootstrap starts, so it has to follow
  # coreImage rather than the fork the default file was written for, and it has
  # to be the qualified name. The bootstrap decides whether an image is present
  # by comparing this string against image.tags, which Podman only ever reports
  # as docker.io/...: an unqualified name never matches, so the image the card
  # already carries looks absent and gets pulled over from the registry.
  #
  # Structured rather than a string substitution, because the core container also
  # needs the two variables the updates service reads: which board this is, and
  # where its release manifest lives. The bootstrap passes `environment` through
  # to the container, and the version chooser only ever rewrites image and tag,
  # so both survive a version change.
  coreEnvironment =
    [ "BLUEOS_BOARD=${cfg.board}" ]
    ++ lib.optional (cfg.updates.manifestUrl != null) "BLUEOS_UPDATES_MANIFEST=${cfg.updates.manifestUrl}";

  startupJson =
    let
      seed = builtins.fromJSON (builtins.readFile "${cfg.source}/bootstrap/startup.json.default");
    in
    pkgs.writeText "blueos-startup.json" (
      builtins.toJSON (
        seed
        // {
          core = seed.core // {
            tag = cfg.container.tag;
            image = coreRepository;
            environment = (seed.core.environment or [ ]) ++ coreEnvironment;
          };
        }
      )
    );

  # The images the card carries, already unpacked into a Podman store. When this
  # is present there is nothing to load or pull, so the truncation checks below
  # are not needed.
  #
  # The store is built from whatever blueos-release names, so this is the switch
  # that decides whether a card mounts its images or unpacks them on first boot.
  bakedStore = pkgs.callPackage ../../packages/blueos-podman-store {
    inherit (cfg.container) images;
  };

  # Where bakedStore is mounted. Naming it rather than deriving it keeps the
  # storage.conf drop-in, the mount unit and the bootstrap unit in agreement.
  storeMount = "/run/blueos-store";

  # The file whose presence proves an image was unpacked completely: its own
  # entrypoint, which is what a truncated load leaves empty. Checked by reading
  # it back out of the loaded image, since that is the only way to see what
  # actually landed in the store.
  sentinelFor =
    image:
    let
      qualified = qualify image;
    in
    if qualified == core then
      "/usr/bin/start-blueos-core"
    else if qualified == bootstrap then
      "/main.py"
    else
      throw "services.blueos.container.images: no sentinel known for ${image}";

  # Only needed when the card does not carry the images itself.
  pullScript = ''
    # bootstrap, and core when the card does not carry it. A pull can be cut
    # short the same way a load can, so a truncated image is dropped and
    # fetched again rather than trusted. Anything load() already proved good is
    # skipped, since verifying it again would start a container for nothing.
    while read -r image sentinel; do
      grep -qxF "$image" "$verified" && continue
      if have "$image" && ! intact "$image" "$sentinel"; then
        echo "Removing truncated $image" >&2
        podman image rm --force "$image" > /dev/null
      fi
      if ! have "$image"; then
        podman pull "$image"
      fi
    done <<'IMAGES'
    ${bootstrap} ${sentinelFor bootstrap}
    ${core} ${sentinelFor core}
    IMAGES
  '';

  # The writable store outlives the read-only one. Changing the release swaps
  # the squashfs a card mounts while /var/lib/containers keeps the layers and
  # the image records built against the old one: every container's writable
  # layer is parented on the image it was created from, and a `pull` or a
  # `commit_version` can leave a record whose layers exist only in the store
  # that is gone. Podman then calls the container's image unknown and refuses
  # to start it, and a stale writable record can also shadow a name the store
  # still provides, so the name resolves and then fails on its layers.
  #
  # `system check` drops the records, but not while a container names them, so
  # the containers go first. Only a container whose image is genuinely missing
  # is removed: one on a self-contained image, such as a commit the user made,
  # still resolves and is left alone. `--quick` skips reading the layer
  # contents, which keeps this cheap enough to run on every boot.
  reconcileStore = ''
    podman ps --all --format '{{.ID}} {{.ImageID}}' | while read -r id image; do
      if [ -z "$image" ] || have "$image"; then
        continue
      fi
      echo "Removing container $id, whose image this card no longer carries" >&2
      podman rm --force "$id" > /dev/null || true
    done
    podman system check --quick --repair > /dev/null 2>&1 || true
  '';

  # Load and truncation detection, only needed when the card does not carry a
  # pre-built store. Kept as one string so the install script does not have to
  # carry dead branches.
  loadMachinery = ''
    # An interrupted load leaves a present but truncated image, which `podman
    # image inspect` reports as healthy: the layer is there, its contents are
    # not. `test -s` inside the image answers it with an exit code, so nothing
    # is printed. That matters because container output goes to the journal:
    # reading the file out to measure it would dump the entrypoint into the
    # journal on every boot, and no log driver is asked to keep it.
    intact() {
      have "$1" || return 1
      podman run --rm --log-driver=none --entrypoint /bin/sh "$1" -c "test -s '$2'" > /dev/null 2>&1
    }

    # Images this boot has already proven good, so the pull loop below does not
    # pay for verifying them a second time.
    verified=$(mktemp)
    trap 'rm -f "$verified"' EXIT

    # Stamps live here; the directory also exists as a tmpfiles rule, but the
    # stamp is written by this unit and must not depend on rule ordering.
    mkdir -p /root/.config/blueos

    # A stamp records which archive a tag's image came from, and the id it had
    # once the load finished. Keying it on the archive's store path is what
    # makes a rebuilt card reload: a new archive is a new path, which no
    # existing stamp covers, where comparing tags alone would keep serving the
    # image an older archive left behind.
    #
    # The stamp and `intact` answer different questions and neither replaces
    # the other: the stamp says the tag came from this archive, `intact` says
    # the bytes survived. A truncated image keeps its id, so an id match alone
    # would vouch for a file that is empty.
    load() {
      local image=$1 archive=$2 sentinel=$3
      local stamp=/root/.config/blueos/.loaded-$(basename "$archive")
      local expected id

      expected=$(cat "$stamp" 2> /dev/null || true)
      id=$(podman image inspect -f '{{.Id}}' "$image" 2> /dev/null || true)
      if [ -n "$expected" ] && [ "$id" = "$expected" ] && intact "$image" "$sentinel"; then
        echo "$image" >> "$verified"
        return 0
      fi

      # Absent, truncated, or left over from another archive. Removed by id,
      # not by tag: `:factory` is another tag on the same image, so removing
      # only `$image` would untag it and leave the damaged layers in place for
      # `load` to reuse. Dropping the id is what forces a real re-unpack.
      if have "$image"; then
        echo "Removing $image, which is not what $archive provides" >&2
        podman image rm --force "$(podman image inspect -f '{{.Id}}' "$image")" > /dev/null
      fi
      rm -f "$stamp"

      podman load --input "$archive"
      if ! intact "$image" "$sentinel"; then
        echo "error: $image is still truncated after loading $archive" >&2
        podman image rm --force "$image" > /dev/null || true
        return 1
      fi
      podman image inspect -f '{{.Id}}' "$image" > "$stamp"
      echo "$image" >> "$verified"
    }
  '';

  installScript = ''
    set -e
    have() { podman image inspect "$1" > /dev/null 2>&1; }

    ${lib.optionalString (bakedStore == null) loadMachinery}

    ${lib.optionalString (bakedStore == null) ''
      ${lib.concatMapStringsSep "\n" (image: ''
        load ${qualify image.image} ${image.archive} ${sentinelFor image.image}
      '') cfg.container.images}

      # Interim: the bootstrap decides whether to pull by asking for a tag with
      # the short name from startup.json, and Podman only ever reports the
      # qualified one, so a loaded image looks absent and gets pulled over from
      # the registry. These tags make the check match. Delete them once a
      # published bootstrap image normalizes the names itself.
      ${lib.concatMapStringsSep "\n" (image: ''
        podman tag ${qualify image.image} ${image.image} 2> /dev/null || true
      '') cfg.container.images}

      ${pullScript}
    ''}

    # Set once and left alone. Tagging on every boot would move the fallback
    # to whatever the card shipped, undoing the version the vehicle is on.
    #
    # Only for loaded archives: the store already carries :factory as a name on
    # the read-only record, and tagging here would copy that record into the
    # writable store, where its layers cannot be resolved.
    ${lib.optionalString (bakedStore == null) ''
      if ! have ${factory}; then
        podman tag ${core} ${factory}
      fi
    ''}

    # Runs before the container below, which is created on whatever image the
    # store provides now.
    ${lib.optionalString (bakedStore != null) reconcileStore}

    # Only create. A container the version chooser replaced is a different one
    # under the same name, and it has to survive the reboot.
    if ! podman inspect --type container ${container} > /dev/null 2>&1; then
      podman create -t \
        --restart unless-stopped \
        --name ${container} \
        --net=host \
        -v /root/.config/blueos/bootstrap:/root/.config/bootstrap \
        -v /var/run/docker.sock:/var/run/docker.sock \
        -v /var/logs/blueos:/var/logs/blueos \
        -e BLUEOS_CONFIG_PATH=/root/.config/blueos \
        ${bootstrap}
    fi

    podman start ${container}
  '';
in
{
  imports = [
    ./options.nix
    ./host.nix
    # Records the BlueOS this generation ships in /etc/blueos/release.json, which
    # is what the UI reports and what the startup.json step reads the tag from.
    ./version.nix
    # Same machinery as the native deployment: the generation is still the thing
    # an update moves, and a generation that boots but whose container never
    # comes up has to be given up on.
    ./rollback.nix
  ];

  config = mkIf cfg.enable {
    assertions = [
      {
        assertion = lib.all (
          image: qualify image.image == core || qualify image.image == bootstrap
        ) cfg.container.images;
        message = "Every image in services.blueos.container.images has to be the one services.blueos.container.coreImage/bootstrapImage and container.tag name, since a loaded archive keeps its own tag rather than taking the one it is started from.";
      }
    ];

    # The store replaces the archives rather than joining them: once it is
    # mounted there is nothing left to `podman load`, so shipping the archives
    # too would just duplicate the same layers on the card.
    sdImage.storePaths =
      if bakedStore != null then [ bakedStore ] else map (image: image.archive) cfg.container.images;

    # What this generation carries, recorded in release.json. A store path
    # identifies the packed images exactly; a card that pulls instead is
    # identified by the reference it pulls, since it has no store of its own.
    services.blueos.container.containerImage =
      if bakedStore != null then "${bakedStore}" else core;

    # Podman serves the Docker API on /run/docker.sock, which is the only
    # interface the bootstrap and the version chooser use.
    virtualisation = {
      podman = {
        enable = mkDefault true;
        dockerCompat = mkDefault true;
        dockerSocket.enable = mkDefault true;
        defaultNetwork.settings.dns_enabled = mkDefault true;
      };
      containers = {
        enable = mkDefault true;
        containersConf.settings.engine = {
          compose_warning_logs = mkDefault false;
          # By default, Podman binds ports without listening,
          # making services undiscoverable by helper
          force_port_listen = mkDefault true;
        };
        registries.settings.unqualified-search-registries = mkDefault [ "docker.io" ];
        # Rootful only: the store is a system-wide mount, and rootless Podman has
        # its own graphroot with different ownership.
        storage.rootful.settings.storage.options.additionalimagestores = mkIf (bakedStore != null) [
          storeMount
        ];
      };
    };

    environment.sessionVariables.CONTAINER_HOST = "unix:///var/run/docker.sock";

    services.journald.settings.Journal.Storage = "persistent";

    environment.etc."dhcpcd.conf".text = "";

    # The target rollback.nix looks for. A unit listed here is what it judges, so
    # the bootstrap has to be in it: it is what creates and starts the BlueOS
    # container, and so the only thing whose health says whether the generation
    # works.
    systemd.targets.blueos = {
      description = "BlueOS";
      wantedBy = [ "multi-user.target" ];
    };

    systemd.tmpfiles.rules = [
      "d /root/.config/blueos/bootstrap 0755 root root -"
      "d /root/.docker 0755 root root -"
      "d /root/.majortom 0755 root root -"
      "d /home/${cfg.user.name}/.docker 0755 ${cfg.user.name} users -"
      "d /run/wpa_supplicant 0755 root root -"
      "d /tmp/wpa_playground 0755 root root -"
      "L /etc/resolv.conf.host - - - - /etc/resolv.conf"
    ];

    systemd.services = {
      # On a card that carries its images there is nothing to pull, so waiting
      # for a DHCP round trip before the container may start buys nothing: that
      # was measured at 19.7s on a Pi 4, over half of userspace. A card built
      # for `offline = false` keeps it, since that one really does pull.
      NetworkManager-wait-online.enable = mkDefault (bakedStore == null);

      # Seeds on first boot, then follows the generation. A generation change
      # means a new squashfs, which carries a different BlueOS image, so the tag
      # the bootstrap starts has to move with it. The version chooser still owns
      # the tag between generations; only a generation change overwrites it.
      blueos-startup-json = {
        description = "Point the BlueOS bootstrap at the generation's image";
        wantedBy = [ "multi-user.target" ];
        before = [ "blueos-bootstrap.service" ];
        path = [
          pkgs.coreutils
          pkgs.gnused
          pkgs.jq
        ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
        };
        script = ''
          set -e
          config=/root/.config/blueos/bootstrap/startup.json
          applied=/var/lib/blueos/updates/applied-generation
          generation=$(readlink -f /run/current-system)

          mkdir -p "$(dirname "$config")"
          if [ ! -e "$config" ]; then
            install -m 0644 ${startupJson} "$config"
          fi

          if [ "$(cat "$applied" 2> /dev/null || true)" = "$generation" ]; then
            exit 0
          fi

          jq --arg tag ${lib.escapeShellArg cfg.container.tag} \
             --arg image ${lib.escapeShellArg coreRepository} \
             --argjson environment ${lib.escapeShellArg (builtins.toJSON coreEnvironment)} \
            '.core.tag = $tag | .core.image = $image | .core.environment = $environment' \
            "$config" > "$config.tmp"
          mv "$config.tmp" "$config"

          mkdir -p "$(dirname "$applied")"
          printf '%s\n' "$generation" > "$applied"
        '';
      };

      blueos-bootstrap = {
        description = "Create and start the BlueOS bootstrap container";
        # Also in blueos.target, which is what rollback.nix judges: the
        # bootstrap is the unit whose health says whether the generation works,
        # because it is what creates and starts the BlueOS container.
        wantedBy = [
          "multi-user.target"
          "blueos.target"
        ];
        after = [
          "podman.socket"
          "blueos-startup-json.service"
        ]
        ++ lib.optional (bakedStore != null) "blueos-podman-store.service";
        requires = [ "podman.socket" ];
        path = [ podman ];

        # Not a oneshot: a oneshot stays in "activating" until the script
        # exits, so multi-user.target would wait for the image work, which is
        # minutes when a card has to load an archive. exec lets the boot finish
        # and BlueOS appear when the container actually starts.
        #
        # No restart, because this script is the one thing that must not be
        # run twice at once. Restarting it kills a `podman load` partway and
        # starts the next attempt on the half-unpacked layers, which is how a
        # present but truncated image is made. Every boot runs it again anyway,
        # so a failure is already retried there.
        serviceConfig = {
          Type = "exec";
          RemainAfterExit = true;
          TimeoutStartSec = 0;
          Restart = "no";
        };
        unitConfig.StartLimitIntervalSec = 0;
        script = installScript;
      };

      sshd = {
        after = [ "systemd-tmpfiles-setup.service" ];
        wants = [ "systemd-tmpfiles-setup.service" ];
      };
    }
    // lib.optionalAttrs (bakedStore != null) {
      # The store ships as one squashfs file: /nix/store canonicalises modes and
      # drops xattrs, and both are load-bearing in an overlay layer, so the
      # directory cannot be shipped directly. Mounting the file also avoids
      # writing 1.5GB into /var/lib/containers/storage on first boot.
      #
      # The mount is what makes the store visible, so it has to happen before
      # anything asks Podman about an image. Every podman invocation reads
      # storage.conf, and that file names this path; a missing mount is an
      # error rather than an empty store.
      blueos-podman-store = {
        description = "Mount the BlueOS image store for Podman";
        wantedBy = [
          "podman.socket"
          "podman.service"
        ];
        before = [
          "podman.socket"
          "podman.service"
        ];
        # Podman reading storage.conf with this path absent is an error rather
        # than an empty store, so the ordering and the dependency are the same
        # edge.
        requiredBy = [
          "podman.socket"
          "podman.service"
        ];
        # Without this the unit takes After=basic.target, and since podman.socket
        # is required to start after this unit while sockets.target is what
        # pulls both in, systemd finds a cycle and deletes the podman.socket job.
        # No socket means no docker.sock, so every podman call fails.
        unitConfig.DefaultDependencies = false;
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          # A switch replaces the store with a different squashfs, and the unit
          # itself changes with it, so systemd restarts it. Unmounting first is
          # what makes the restart take effect: without it the old store stays
          # mounted and the bootstrap starts the image this generation replaced.
          #
          # Best effort, because a running container holds the store's layers
          # open and the unmount is then refused. Failing here would abort the
          # whole switch; the start script refuses to serve a stale store
          # instead, which reports the same thing without wedging activation.
          ExecStop = pkgs.writeShellScript "blueos-podman-store-stop" ''
            if ${pkgs.util-linux}/bin/mountpoint -q ${storeMount}; then
              if ${pkgs.util-linux}/bin/umount ${storeMount}; then
                rm -f /run/blueos-store.sqfs
              else
                echo "${storeMount} is still in use; a reboot is needed to mount the new store" >&2
              fi
            else
              rm -f /run/blueos-store.sqfs
            fi
          '';
        };
        # The unit's PATH is otherwise empty; mount and mountpoint come from
        # util-linux.
        path = [ pkgs.util-linux ];
        script = ''
          set -e
          # The path of the mounted squashfs, in a tmpfs, so it describes this
          # boot rather than surviving into one where nothing is mounted.
          marker=/run/blueos-store.sqfs
          wanted=${lib.escapeShellArg "${bakedStore}/store.sqfs"}
          mkdir -p ${storeMount}
          if mountpoint -q ${storeMount}; then
            if [ "$(cat "$marker" 2> /dev/null || true)" = "$wanted" ]; then
              exit 0
            fi
            # The bootstrap container keeps its layers open, so a switch cannot
            # replace the store while BlueOS is running. Serving the old one is
            # better than failing the unit: podman.service requires this unit,
            # so a failure here stops the whole boot. The next boot mounts the
            # store this generation names.
            if ! umount ${storeMount}; then
              echo "${storeMount} still holds the previous store; it is replaced on the next boot" >&2
              exit 0
            fi
            rm -f "$marker"
          fi
          mount -t squashfs -o loop,ro "$wanted" ${storeMount}
          printf '%s\n' "$wanted" > "$marker"
        '';
      };
    };
  };
}
