# BlueOS e2e

Playwright suite with one file per BlueOS page. Each file tests a minimal feature of its page on a real vehicle, with
the frontend running in pirate mode.

```bash
bun install --cwd e2e
bunx --cwd e2e playwright install chromium
BLUEOS_URL=http://blueos.local bun --cwd e2e e2e
```

The vehicle address comes from `BLUEOS_URL`, default `http://192.168.2.2`.

Pirate mode and the language are frontend settings, the fixture answers the settings request with pirate mode on and
English, so nothing is written on the vehicle.

`E2E_BOARD` is the board connected to the vehicle, `Navigator` by default. Set it to `none` on a vehicle without a
board, and the tests select SITL as the board.

The setup tests run before the page tests. `--no-deps` skips them, to run the page tests on a vehicle already set up.

## Run on the SIL VM

The SIL VM runner is in `tests/e2e` on master. It starts BlueOS in a VM and sets `BLUEOS_URL` and `E2E_BOARD=none`.
The CI runs the tests with it.

1. In a master checkout, set the images in `tests/e2e/.env` to the `1.4-dev` tags. `env.example` has the `master` ones.
2. Run:

```bash
cd tests/e2e
uv run --env-file .env python -m targets.sil -- bun --cwd <path to this checkout>/e2e e2e
```
