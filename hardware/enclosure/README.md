# radar-synth enclosure

Two-part 3D-printed box for the radar synth board, 56.2 x 62.2 x 17.9 mm. It is for bench use with
the XIAO soldered flat to the board.

![Base, board and lid](assembly.png)

## Print

- `stl/base.stl` and `stl/lid.stl`, already in print orientation. The lid prints top face down.
- PETG or PLA, 0.4 mm nozzle, **0.2 mm layers including the first**, 3 walls, no supports.
- For another layer height, change `layer` and export again. Every mating face sits on a whole layer.
- Do not use carbon-fiber or metal-filled filament. It can detune or block the RF side.

### Colors

RadarFlow blue (`#0C65A7`) and white, with one filament change:

- **Lid:** start in blue and change to white after the third layer (at 0.6 mm). The logo and labels
  are cut through the blue, so the white shows in them. In the slicer, add a pause or a
  filament change at the start of layer 4.
- **Base:** blue.

`face_color`, `lid_color` and `base_color` only change the preview.

## Order in nylon

`stl/nylon/base.stl` and `stl/nylon/lid.stl` are for a print service such as JLC3DP: plain **PA12, MJF**. One base and one lid
per module. Order one set and try it before the rest.

- Same outside size and board fit as the home-print version. These parts differ:

| | Home print | Nylon |
|---|---|---|
| Gap between lid and base, per side | 0.2 mm | 0.35 mm |
| Seam between the halves (at least) | 0.2 mm | 0.5 mm |
| Logo and label depth | 0.6 mm | 0.8 mm |
| Label and ring line width | 0.65 and 0.7 mm | 0.8 mm |
| Screw hole, nut pocket | 2.9, 5.25 mm | 3.0, 5.3 mm |

- The sizes follow JLC3DP's published limits: 0.3 mm tolerance, 1.0 mm walls, 0.8 mm grooves. In the model the lid
  still fits with a 0.3 mm shift in any direction. No nylon part has been made or measured.
- The parts are one color. Do not choose a carbon-filled or metal-filled grade: it can detune or block the RF side.
- The nuts may sit loose. A drop of glue holds them while you assemble.

## Assemble

Four M2.5 x 12 socket head screws and four M2.5 hex nuts.

1. Press the nuts into the pockets under the base. They should stay in when you turn it over.
2. Lower the board into the base. The connectors drop into their notches.
3. Fit the lid and drive the screws from the top. The lid clamps the board at its four corners and
   leaves a small gap at the seam by design (0.3 mm for the home print).

## Design

- The box splits at the SMA centreline because there are SMAs on both sides, so the board cannot
  slide into closed holes. An open tray was rejected because it leaves the board exposed.
- USB-C and J6 sit one above the other and share one window.
- The wall is recessed around each SMA so a mating nut can tighten fully.
- Slots in both end walls of the base let air pass under the board, where the LT3045 supply (U8)
  sits. They are not in the floor because a table would block them.
- Two small holes reach the XIAO's buttons with a paper clip: **B = boot, R = reset**. The
  plain hole below them shows D2.
- The logo is the unchanged single-color mark from `radar-flow/apps/www/public/brand`.
- The labels use `stroke-font.scad` because the insides of A, B and R in a normal font were too
  thin for the slicer to print.
- The small gaps in A, B, R and the button rings are deliberate. They join the blue inside each shape
  to the rest of the first layer, so no small piece can come loose from the bed.
- **There is no RF shielding.** The plastic is transparent at these frequencies.

## Check on the first print

- Clearances are defaults, not measurements of this printer (`profile_measured = false` in
  `printer-profile.scad`).
- Connector positions come from the KiCad 3D models. The XIAO model is the ESP32-S3, not the Plus.
  Seeed's front view of the Plus shows the same button layout, but check the holes on the real module.
- Feel the base near U8 after ten minutes with the RF on. Its temperature is not measured. If it runs
  hot, print in PETG rather than PLA.
- J6 sits about 4 mm inside the wall. Check that you can unplug its cable.
- The USB window takes a cable plug body up to about 13 x 7 mm.

## Export again

```bash
openscad --backend=manifold --export-format binstl -D 'part="base_print"' -D '$fn=96' -o stl/base.stl radar-synth-enclosure.scad
openscad --backend=manifold --export-format binstl -D 'part="lid_print"' -D '$fn=96' -o stl/lid.stl radar-synth-enclosure.scad
```

For nylon, add `-D 'process="mjf"'` and write to `stl/nylon/`.

`printable-lib.scad` and `printer-profile.scad` are copies from the `sigma0-openscad-cad` skill.
