# One command line for the board

2026-12-30.

## Intent

One tool to control the synth and then see what it does. Before this, `tools/synthscope` had nine
unrelated top-level commands, worked only from its own folder, and its step test tuned the board
by starting a second copy of the tool.

## Design

- The code lives in `cli/`, as the package `radar_synth`. `./radar-synth` runs it from any folder.
- Four groups: `synth` controls, `view` shows, `measure` judges, `radio` looks after the receiver.
- `measure steps` tunes the board directly and always restores its frequency.
- `--board` is always a serial port and `--port` always a web port.
- `synth/`, `radio/` and `analysis/` do not import `commands/` or `view/`, and `synth/` does not
  import the others.
- Recordings keep their `synthscope:` field names so that old files still load.

## Approaches

| Approach | Trade-off |
|---|---|
| **Move, regroup and rename (chosen)** | One clean tool; old command names stop working |
| Keep the old names as aliases | Nothing breaks, but two ways to do everything |
| Add a thin wrapper over two tools | Least work, but control and measurement stay apart |

## Limits

The viewer and `measure` cannot share a radio, so only one runs at a time.
