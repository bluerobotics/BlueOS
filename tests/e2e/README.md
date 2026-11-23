# BlueOS e2e tests

End-to-end tests that run a full BlueOS (bootstrap + core) in different targets (QEMU VM, real hardware).

## Requirements

- `docker`, `qemu-system-x86_64`, `ssh`, `sshpass`
- `uv`
- `/dev/kvm` (without it the VM runs, but very slowly)

## Release branches

The CI of the release branches (like `1.4-dev`) also runs these tests, against their own images. Tests must pass on
them too.

## Build the VM image

The tests need the VM disk image at `.cache/sil.qcow2`. Build it once, and again whenever `targets/sil/image/` changes:

```bash
cd tests/e2e
./targets/sil/image/build.sh
```

## Run the tests

```bash
cd tests/e2e
cp env.example .env              # choose the BlueOS images under test
uv run --env-file .env pytest
uv run --env-file .env pytest scenarios/core -v
```

`E2E_CORE_IMAGE` and `E2E_BOOTSTRAP_IMAGE` select the images. Defaults are the `master` tags. Missing images are pulled
and loaded into the VM.

## Test a local BlueOS build

Build the core image from this checkout and point the tests to it:

```bash
docker build --platform linux/amd64 \
  --build-arg GIT_DESCRIBE_TAGS=$(git describe --tags --long --always) \
  --build-arg GIT_COMMIT_DATE=$(git log -1 --format=%cI) \
  --tag local/blueos-core:dev --file core/Dockerfile core
```

Without `GIT_DESCRIBE_TAGS` the image gets `0.0.0-999-g00000000`. The distance 999 marks a local build: the
UI shows it as the version and never treats it as a tag build.

Run it from the repository root. Then set it in `tests/e2e/.env`:

```
E2E_CORE_IMAGE=local/blueos-core:dev
```

## Run the VM only

Starts the VM without running tests, to use BlueOS VM interactively:

```bash
cd tests/e2e
uv run --env-file .env python -m targets.sil
```

It prints the URLs when BlueOS is ready and opens a Python prompt with the running VM as `target`. Press Ctrl+D to stop
the VM.

Here is an example of how to use the interactive prompt:

```python
>>> from blueos.core import BlueOS
>>> BlueOS(target.base_url).version()
>>> print(target.shell("sudo docker ps"))
>>> from features.network import Router, WifiNetwork
>>> with target.feature(Router).access_point(WifiNetwork("MyWifi", "12345678"), channel=6):
...     input("broadcasting MyWifi, press enter to stop it")
```

Changes made inside the VM are lost when it stops.

## Run a command against the VM

Anything after `--` runs once BlueOS is ready, and the VM stops when it ends. The exit code is the command's. The
command gets `BLUEOS_URL`, `E2E_BOARD=none` and `E2E_SIL_VM=true`. The CI runs the frontend tests this way.

```bash
cd tests/e2e
uv run --env-file .env python -m targets.sil -- sh -c 'curl -s $BLUEOS_URL/version-chooser/v1.0/version/current'
```
