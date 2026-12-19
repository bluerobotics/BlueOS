{
  lib,
  bun,
  date,
  nodejs,
  rev,
  src,
  stdenvNoCC,
  version,
  writableTmpDirAsHomeHook,
}:
let
  cleanedSrc =
    let
      target = "/core/frontend";
    in
    lib.cleanSourceWith {
      inherit src;
      filter =
        path: _type:
        let
          rel = lib.removePrefix (toString src) (toString path);
        in
        rel == "" || lib.hasPrefix (rel + "/") target || rel == target || lib.hasPrefix (target + "/") rel;
    };

  frontendSrc = "${cleanedSrc}/core/frontend";

  nodeModules = stdenvNoCC.mkDerivation {
    pname = "blueos-frontend-node-modules";
    inherit version;
    src = frontendSrc;

    impureEnvVars = lib.fetchers.proxyImpureEnvVars;

    nativeBuildInputs = [
      bun
      writableTmpDirAsHomeHook
    ];

    dontConfigure = true;

    buildPhase = ''
      runHook preBuild

      export BUN_INSTALL_CACHE_DIR=$(mktemp -d)
      bun install \
        --cpu='*' \
        --os='*' \
        --frozen-lockfile \
        --ignore-scripts \
        --no-progress

      runHook postBuild
    '';

    installPhase = ''
      runHook preInstall

      mkdir -p $out/core/frontend
      find . -type d -name node_modules -exec cp -R --parents {} $out/core/frontend \;

      runHook postInstall
    '';

    dontFixup = true;

    outputHash = "sha256-wCUIok7CzilDRv9r1T0qF4cM6972auFQRPf0cNItc/I=";
    outputHashAlgo = "sha256";
    outputHashMode = "recursive";
  };
in
stdenvNoCC.mkDerivation {
  pname = "blueos-frontend";
  inherit version;
  src = frontendSrc;

  nativeBuildInputs = [
    bun
    nodejs
    writableTmpDirAsHomeHook
  ];

  configurePhase = ''
    runHook preConfigure

    cp -R ${nodeModules}/core/frontend/node_modules node_modules
    patchShebangs node_modules

    runHook postConfigure
  '';

  buildPhase = ''
    runHook preBuild

    # Parsed by App.vue as a git describe string. No `tags/` prefix because this
    # is not a tagged build: the link then goes to the commit. The `-g` hash
    # keeps the shape main.ts checks before enabling Sentry.
    export VITE_APP_GIT_DESCRIBE="${version}-0-g${builtins.substring 0 7 rev}"

    # Pinned rather than read from the clock: a wall-clock value would make
    # every build a different store path.
    export VITE_BUILD_DATE="${date}"

    # Selects the generation-based version chooser.
    export VITE_BLUEOS_UPDATES=nixos

    # Upstream's Dockerfile raises this for the same reason: the bundle
    # otherwise dies with "JavaScript heap out of memory".
    export NODE_OPTIONS=--max-old-space-size=8192

    bun run build

    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall

    mkdir -p $out/share
    cp -R dist $out/share/blueos-frontend

    runHook postInstall
  '';
}
