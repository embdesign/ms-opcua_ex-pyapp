# packaging — standalone bundles

This directory turns the repository into archives that run **without Python**
and without `uv` on the target machine.

| File | Purpose |
|---|---|
| `opcua-workbench.spec` | windowed desktop bundle (`opcua-workbench`, `opcua-workbench.exe`) |
| `opcua-wb-export.spec` | console bundle (`opcua-wb-export`, `opcua-wb-export.exe`) — Qt-free |
| `opcua-wb-compare.spec` | console bundle (`opcua-wb-compare`, `opcua-wb-compare.exe`) — Qt-free, never connects |
| `launchers/*.py` | tiny entry scripts PyInstaller analyses as plain scripts |
| `../.github/actions/build-bundles/action.yml` | shared build step used by both workflows |
| `../.github/actions/smoke-bundles/action.yml` | shared smoke test used by both workflows |
| `../.github/workflows/package.yml` | build on push/PR, upload artefacts |
| `../.github/workflows/release.yml` | build on a `v*` tag, attach to the GitHub Release |

Nothing here is committed as a binary: builds are produced by GitHub Actions or
locally, and `dist/` and `build/` are already ignored by `.gitignore`.

The demo server and the other headless commands (`opcua-wb-demo-server`,
`opcua-wb-read`, `opcua-wb-status`, `opcua-wb-check`, `opcua-wb-conditions`,
`opcua-wb-history`, `opcua-wb-monitor`, `opcua-wb-events`, `opcua-wb-write`,
`opcua-wb-nodes`, `opcua-wb-file`, `opcua-wb-sequence`) are **not** bundled:
they run from a `uv` checkout (`uv run <command> --help`). Adding more specs is
left until a build has been verified on both CI platforms.

`opcua-workbench` bundles the GUI, the certificate summary and the trust store.
`opcua-wb-compare` **is** bundled because it needs neither a server nor a
display: two saved snapshots are compared as files.

## Build locally

```bash
uv sync
uv run --with pyinstaller==6.22.3 pyinstaller --noconfirm --clean \
    --distpath dist/pyinstaller --workpath build/pyinstaller \
    packaging/opcua-workbench.spec

uv run --with pyinstaller==6.22.3 pyinstaller --noconfirm --clean \
    --distpath dist/pyinstaller --workpath build/pyinstaller \
    packaging/opcua-wb-export.spec

uv run --with pyinstaller==6.22.3 pyinstaller --noconfirm --clean \
    --distpath dist/pyinstaller --workpath build/pyinstaller \
    packaging/opcua-wb-compare.spec
```

Result:

```
dist/pyinstaller/opcua-workbench/   opcua-workbench[.exe] + _internal/
dist/pyinstaller/opcua-wb-export/   opcua-wb-export[.exe] + _internal/
dist/pyinstaller/opcua-wb-compare/  opcua-wb-compare[.exe] + _internal/
```

Measured Linux one-folder sizes (2026-12-31, PyInstaller 6.22.3, Python 3.11):
**opcua-workbench 195 MB, opcua-wb-export 43 MB, opcua-wb-compare 43 MB**. Qt's
own shared libraries dominate the GUI bundle; the Python-level `excludes` in the
specs keep both command-line bundles Qt-free.

A wheel (`uv build`) is **not** equivalent: it still needs Python plus a
dependency install on the target.

## Cross-building is not possible

A Windows `.exe` must be produced on Windows. CI covers both platforms:

* `ubuntu-22.04` — pinned on purpose. Bundles built there need glibc 2.35, which
  covers Debian 12, Ubuntu 22.04+ and RHEL/Rocky 9. Building on `ubuntu-latest`
  (24.04, glibc 2.39) would silently exclude Debian 12.
* `windows-latest` — a Windows Server x64 runner; the output runs on Windows
  10/11.

The PyInstaller version is pinned in `.github/actions/build-bundles/action.yml`
and passed through `uv run --with`, so `uv.lock` is untouched and a release
cannot change a good build silently.

## Linux runtime libraries

The bundle carries Qt but **not** the system graphics stack and **not** a GL
driver. Qt6Gui links `libEGL.so.1` and `libGL.so.1` directly — the offscreen
platform plugin included — so even a headless `--self-check` fails without them:

```
ImportError: libEGL.so.1: cannot open shared object file: No such file or directory
```

Every desktop installation already has these. On a minimal or server system:

```bash
sudo apt-get install -y --no-install-recommends \
  libegl1 libgl1 libglib2.0-0 libfontconfig1 libfreetype6 libdbus-1-3 \
  libx11-6 libx11-xcb1 libxcb1 libxcb-cursor0 libxcb-icccm4 libxcb-image0 \
  libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0 \
  libxcb-xinerama0 libxcb-xkb1 libxkbcommon0 libxkbcommon-x11-0 libxi6 \
  libxrender1 libsm6 libice6
```

CI installs these *after* the build on purpose: bundling the GL/EGL stack would
pin one vendor dispatch layout and break on machines with a different driver.
`libxcb-cursor0` matters in practice — Qt 6.5+ refuses to start on X11 without
it and Ubuntu 22.04 does not pull it in by default.

## What the bundle does *not* contain

* No credentials, certificates, trust store or project files. The trust store
  and settings are created per user on first start (`AppSettings`, `TrustStore`),
  in the same locations the `uv`-run build uses, so a bundled install and a
  source install on the same machine share their configuration.
* No Python. On Linux the usual X11/Wayland client libraries of the distribution
  are still needed.
* No demo server, and no headless command beyond `opcua-wb-export` and
  `opcua-wb-compare`.

Windows builds are unsigned, so SmartScreen warns on first launch. Signing needs
an Authenticode certificate kept outside this repository.

## Artefact names

```
opcua-workbench-linux-x64.zip    opcua-workbench-windows-x64.zip
opcua-wb-export-linux-x64.zip    opcua-wb-export-windows-x64.zip
opcua-wb-compare-linux-x64.zip   opcua-wb-compare-windows-x64.zip
```

Each archive contains the bundle folder (`opcua-workbench/`,
`opcua-wb-export/` or `opcua-wb-compare/`); unpack it and run the executable
inside.

## Verifying a build

`.github/actions/smoke-bundles/action.yml` runs exactly these checks in both
workflows:

```bash
./dist/pyinstaller/opcua-wb-export/opcua-wb-export --version      # must name the pyproject version
./dist/pyinstaller/opcua-wb-export/opcua-wb-export --help

./dist/pyinstaller/opcua-wb-compare/opcua-wb-compare --version
./dist/pyinstaller/opcua-wb-compare/opcua-wb-compare --help
# offline: the committed sample against itself must report no difference (exit 0)
./dist/pyinstaller/opcua-wb-compare/opcua-wb-compare \
    --reference examples/demo-address-space.json \
    --candidate examples/demo-address-space.json > /dev/null
./dist/pyinstaller/opcua-wb-compare/opcua-wb-compare \
    --reference examples/demo-nodeset2.xml \
    --candidate examples/demo-nodeset2.xml > /dev/null

# the windowed bundle starts, builds its window and leaves through the normal shutdown
QT_QPA_PLATFORM=offscreen ./dist/pyinstaller/opcua-workbench/opcua-workbench --self-check
./dist/pyinstaller/opcua-workbench/opcua-workbench --version
```

The two sample files are generated from the local demo server by
`uv run python scripts/generate_example_snapshot.py` and committed: the frozen
comparison must read them without Python, a server or a display.

A frozen build that lost its distribution metadata would report `0.0.0+unknown`;
the smoke test fails on that instead of accepting a passing `--version`.

`cryptography` is a **runtime** dependency (the certificate summary, the trust
store and the CLI's certificate reading), so the GUI bundle contains its OpenSSL
backing library. PyInstaller's own hooks collect it; the smoke test starts the
window through `--self-check`, which imports the same modules the approval path
uses.
