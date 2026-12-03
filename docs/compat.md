# Compatibility

`compat.json` at the repository root is the machine-readable version of this page.

## omp

| | |
|---|---|
| Minimum | 18.18.0 |
| Tested (omp-services) | 18.18.0, 18.19.0, 19.0.0 |

Only a listed version has been run. The extension uses omp's documented extension API for everything it needs, plus two
omp-internal modules that are loaded optionally (see `ompInternals` in `compat.json`): if either goes away the extension
still loads and works, and loses one feature (live self-disable) or reads only defaults and environment variables.

`make gate` loads every plugin in a real omp in a scratch home and checks that it registers what it should. Run it
against a new omp release before adding that release to `tested`.

### `omp-session-control`

Tested with omp 18.19.0 and 19.0.0: the real-omp integration suite (`plugins/omp-session-control/tests/integration/test_tui.py`,
16 tests, a real terminal session in a scratch home with a fake model) passes on both. It needs omp 18.19 or newer (plan
notes and compaction), so 18.18.x is no longer listed as tested: on 18.18.3 the suite fails two tests that expect those.
The extension still loads on 18.18.x and offers the operations the host has.

Two behaviours differ between the tested versions; the plugin reports the host's state in both:

- **`save`**: omp 18.19 writes the plan, leaves plan mode and clears into a new session. omp 19.0.0 writes the plan and
  keeps the review open and answerable (it sends no `plan_review_resolved`).
- **`execute`**: clears the context into a new session a moment after the pick. Between omp's `session_before_switch` and
  `session_switch` (about 30 ms on 19.0.0, measured) the plugin refuses every changing operation with `busy`, as
  `docs/protocol/control-1.md` describes, so an answer sent again right after `execute` can see `busy` once before
  `not_accepted`.

### `omp-private-relay`

Tested with omp 18.18.0, 18.18.3, 19.0.0 and 19.4.1 (the 18.18 web client's patch also applies, byte for byte, to the 18.18.0 sources; the pinned build is from v18.18.3). The relay uses omp
through its command line and its Collab wire contract only (see `ompInterfaces` in `compat.json`), not through the
extension API. Its web client is **built per omp minor** from omp's release tag and pinned by hash (`webBuilds` in
`compat.json`, mirrored in `plugins/omp-private-relay/web-builds.json`); a minor without a build needs a patch file
(`patches/collab-web-<minor>.patch`) and a new build before it can be listed. The build is reproducible: the same tag
built with the same Bun gives the same content hash, which a release job compares with the pinned value.

### `omp-dashboard`

Tested with omp 18.18.0, 18.18.3 and 19.0.0. It uses omp through its command line only (`omp --version`, `omp collab list --json` and `omp collab link --json` at JSON version 1, `omp config get`), plus `session-control/1` for Stop and Rename and `relay-check/1` for the relay. `doctor` fails on an omp older than 18.18.0 and warns on a version not listed in `ompTested`. The dashboard page is built with Bun and committed, pinned by hashes (`plugins/omp-dashboard/ui-build.json`). Sign-in adapters (`auth.adapter`): `loopback-only`, `tailscale-serve` and, from 0.2.0, `both` (the local address and Tailscale Serve at once); config schema 1 is unchanged in shape, `both` is one more allowed value.

### `omp-memory`

`ompTested` lists the real binaries run: **18.18.0**, **18.18.3** and **19.0.0**. `ompVerifiedRange` lists the contiguous published `@oh-my-pi/pi-mnemopi` library releases checked separately: **18.18.0 to 19.0.0**, using the structural SQL check, write test and importer suite. The real 19.0.0 binary also passed the synthetic-data smoke cycle. The importer writes through the published library at **exactly omp's version** and refuses another version. Before a write the library must also pass a write test in a scratch bank; a failure names the step. The structural SQL check looks for the statements the importer relies on in the package and, when it is big enough to scan, in the omp binary; when it cannot be scanned `doctor` warns and does not claim parity.

**Tested** on **macOS arm64** (MacBook and Mac mini) and in an **Ubuntu 24.04 arm64 container** as a non-root user; **not tested** on Linux x64, on a Linux whose userland is neither GNU nor BSD (musl, busybox), or with other omp versions. Windows is not supported. On Linux x64, the install script of `onnxruntime-node` (fetched by `setup` through omp's library) downloads CUDA binaries from GitHub unless `ONNXRUNTIME_NODE_INSTALL_CUDA=skip` is set; that was read from the script and not run.

### `omp-workflow`

Tested with omp 19.0.0. It uses omp through its command line only (`omp config list --scope global --json`,
`omp config get`, `set` and `reset`, `omp config path`, and `omp models --json` to check which models are available).
A setting this omp does not know is skipped and reported, not treated as an error.

## Bun

The extension runs on the Bun that omp embeds (1.4.4 in omp 19.0.0). `omp-memory`'s importer runs on a Bun 1.4.4 or newer that it finds on `PATH` or in the usual places (never the omp binary: the importer runs `omp --version` itself). So does `omp-private-relay`: it runs as `BUN_BE_BUN=1 <omp> <script>`, never needs a separate Bun or Node, and refuses to start on a Bun older than 1.4.4 (the version collab-web's build needs). Running the tests here needs Bun 1.4.4 or newer.

## Python

`omp-services` and `omp-dashboard` need Python 3.10 or newer and no third-party packages; they are tested on 3.10 and 3.14 on macOS and on Ubuntu. `omp-memory` needs Python 3.10 or newer, standard library only, and was run on 3.14 (macOS) and 3.13 (Debian 13).
macOS's own `/usr/bin/python3` is 3.9 and is refused with a message that says what to install.

## Platforms

macOS and Linux (`omp-memory`: macOS arm64 and an Ubuntu 24.04 arm64 container were run; Linux x64, musl and busybox were not, see `platformsTested` and `platformsNotTested` in `compat.json`; its scripts use POSIX tools plus `sqlite3` and `shasum` or `sha256sum`, and it finds open banks with `lsof` or, on Linux without it, `/proc`). Not Windows: omp uses named pipes there, and this repository's plugins use Unix sockets. Listener ownership checks use `lsof` on macOS and `/proc/net/tcp` (or `ss`) on Linux. Tailscale Serve's header behaviour was tested against a real Serve on macOS (Tailscale 1.104.5: a caller-sent `Tailscale-User-Login` is replaced, a caller-sent Funnel header is removed); the `both` adapter was also run against a real Serve route on macOS (Tailscale 1.104.4) with the local address, the tailnet name and Tailscale stopped. Not tested on Linux, and not with a real non-owner tailnet identity.

## Protocols

| Protocol | Versions | Document |
|---|---|---|
| `session-control` | 1 | [`protocol/control-1.md`](protocol/control-1.md) |
| `health` | 1 | [`protocol/health-1.md`](protocol/health-1.md) |
| `services` | 1 | [`protocol/services-1.md`](protocol/services-1.md) |
| `config` | 1 | — |
| `pairing-store` | 1 | [`protocol/pairing-store-1.md`](protocol/pairing-store-1.md) |
| `relay-check` | 1 | [`protocol/relay-check-1.md`](protocol/relay-check-1.md) |
| `dashboard-config` | 1 | — |
| `ui-build` | 1 | — |

Protocol numbers change only by spec, independently of plugin versions.
