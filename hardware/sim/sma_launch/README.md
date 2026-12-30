# SMA launch simulation (J4)

openEMS model of the edge-launch SMA at J4: 0.31 mm microstrip (port 1) to the SMA coax (port 2).
It was used to choose the launch in commit `740dc73`.

![S-parameters](sma_launch_sparams.png)

| Launch (fine mesh) | Loss 2.4 GHz | Loss 5.8 GHz | Loss 6.4 GHz | Return loss 5.8 GHz |
|---|---|---|---|---|
| `original_fine`: taper, solid In1 | 1.57 dB | 3.65 dB | 3.77 dB | 2.8 dB |
| `proposal_fine`: taper kept, In1 and In2 cut | 0.27 dB | 0.38 dB | 0.36 dB | 13.6 dB |
| `committed_fine`: no taper, In1 cut | 0.16 dB | 0.19 dB | 0.19 dB | 27.7 dB |

Loss includes about 11 mm of trace. The committed In1 opening is 3.2 mm wide and runs from 3.7 mm inside
the board edge to the edge. In2 and B.Cu stay solid.

## Files

- `launch.py`: the model. `RUNS` lists every run.
- `results.tsv`: reflection and transmission (complex, 0.1 GHz steps) for every run. `*_reverse` runs are
  driven from the connector, so their reflection is S22 and their transmission is S12.
- `plot.py`: draws the plot from `results.tsv`.

## Running it

Needs a Python with openEMS and CSXCAD, which are built from source, plus numpy; `plot.py` also needs matplotlib.
The results came from openEMS v0.37.0-50-g1d710c2 and CSXCAD v0.7.0-9-gfdff4b5.

```bash
python launch.py committed
```

Output goes to `runs/`, which git ignores. A standard-mesh run is about 1.2 million cells and took one to two
minutes on an 18-core Mac. A fine-mesh run is about 2.7 million cells and takes several times longer.
`launch.py` does not update `results.tsv`.

## Checks

- Fine against standard mesh: loss moves by 0.1 dB or less.
- Driving from the connector gives the same loss within 0.05 dB.
- The line impedance comes out at 50.6 ohm; a hand calculation gives about 52 ohm.
- `committed_gap_0p25`: connector 0.25 mm off the edge, 25.2 dB return loss at 5.8 GHz.
- `both_cut_*`: opening width and permittivity tolerances. These also had In2 cut, unlike the board.

## Limits

- Simulation only. Nothing has been measured; check the first board on a VNA.
- Only J4 is modelled. J5 has the same launch but slightly different vias nearby.
- Copper is lossless and has no thickness. Solder mask and solder are left out.
- The connector shape comes from KiCad's 3D model, not Samtec's drawing. The PTFE bore (4.21 mm) is an assumption
  that gives 50 ohm.
- Geometry is typed into `launch.py`, not read from the board file. Update it if the launch or stackup changes.
