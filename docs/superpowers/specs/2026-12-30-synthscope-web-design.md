# synthscope web spectrum analyzer

Approved 2026-12-30. Since renamed: `synthscope serve` is now `radar-synth view`, in `cli/src/radar_synth/view/`.
See [the common CLI design](2026-12-30-common-cli-design.md).

## Intent

Show the synth's spectrum live in a browser, using the ADALM-PLUTO, with the measurements needed
to judge the synth. The page and the command line must give the same verdicts, so both use
`measure.py` and `dsp.py`.

## Behaviour

- `synthscope serve start --atten 40` runs the server in the background, for this computer only.
  `--external` also serves the local network. `serve stop` and `serve status` manage it.
- `--sim MODE` replaces the radio. Without it, the existing 25 dB minimum attenuation applies.
- Live view: spectrum with peak and delta markers, averaging, max hold and spurs; phase noise;
  frequency over time; waterfall.
- On request: lock check, wide sweep, guided step test.
- Other computers can watch but not change anything. There is no login. Only connections from the
  loopback address may control, and the Host and Origin headers are checked so that another web
  site cannot reach the server through the user's browser.

## Approaches

| Approach | Trade-off |
|---|---|
| **Starlette, WebSocket and a plain page (chosen)** | Small, no frontend build; plots are our own code |
| React app | Better for a large interface, but a second toolchain for one screen |
| Streamlit or Dash | Quick to start, weaker for smooth live plots and markers |

## Structure (`src/synthscope/web/`)

| Module | Job |
|---|---|
| `schema.py` | Validated settings and commands from the browser |
| `frames.py` | Pure functions from captures and reports to messages |
| `live.py` | What carries over between captures: signal following and the phase noise average |
| `engine.py` | The one thread that owns the receiver: live captures and jobs |
| `hub.py` | Hands the newest message of each kind to each viewer; a slow viewer skips frames |
| `app.py` | HTTP, WebSocket and access rules |
| `daemon.py` | Background process: start, stop, status |
| `static/` | The page |

## Limits

Levels are dBFS, not dBm. Phase noise includes the receiver's. Harmonics above 6 GHz are out of
reach. The server holds the radio while it runs.
