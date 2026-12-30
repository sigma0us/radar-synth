# radar-synth enclosure

Two-part 3D-printed box for the radar synth board, 56.2 x 62.2 x 17.7 mm. It is for bench use with
the XIAO soldered flat to the board.

![Base, board and lid](assembly.png)

## Print

- `stl/base.stl` and `stl/lid.stl`, already in print orientation. The lid prints top face down.
- PETG or PLA, 0.4 mm nozzle, 0.2 mm layers, no supports.
- If you change the layer height, set `bridge_layer` to match and export again. It sizes the small
  steps that let the screw holes print above the nut and screw-head recesses.

## Assemble

Four M2.5 x 12 socket head screws and four M2.5 hex nuts.

1. Press the nuts into the pockets under the base.
2. Lower the board into the base. The connectors drop into their notches.
3. Fit the lid and drive the screws from the top. The lid clamps the board at its four corners and
   leaves a 0.2 mm gap at the seam by design.

## Design

- The box splits at the SMA centreline because there are SMAs on both sides, so the board cannot
  slide into closed holes. An open tray was rejected because it leaves the board exposed.
- USB-C and J6 sit one above the other and share one window.
- The wall is recessed around each SMA so a mating nut can tighten fully.
- The two small lid holes reach the XIAO boot and reset buttons with a paper clip. The larger hole
  shows D2.
- **There is no RF shielding.** The plastic is transparent at these frequencies.

## Check on the first print

- Clearances are defaults, not measurements of this printer (`profile_measured = false` in
  `printer-profile.scad`).
- Connector positions come from the KiCad 3D models. The XIAO model used was the ESP32-S3, not the
  Plus, so check the button holes against the real module.
- The USB window takes a cable plug body up to about 13 x 7 mm.

## Export again

```bash
openscad --backend=manifold --export-format binstl -D 'part="base_print"' -D '$fn=96' -o stl/base.stl radar-synth-enclosure.scad
openscad --backend=manifold --export-format binstl -D 'part="lid_print"' -D '$fn=96' -o stl/lid.stl radar-synth-enclosure.scad
```

`printable-lib.scad` and `printer-profile.scad` are copies from the `sigma0-openscad-cad` skill.
