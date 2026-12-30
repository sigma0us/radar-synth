#!/usr/bin/env python3
"""J4 edge-launch SMA on the radar-synth board: microstrip port 1 -> SMA coax port 2.

Coordinates in mm: X = 0 at the board edge (negative = on the board), Y = 0 on the RF line,
Z = 0 on B.Cu. Copper is zero-thickness PEC, so conductor loss is excluded.
Board numbers: radar-synth.kicad_pcb. Connector numbers: KiCad STEP of Samtec SMA-J-P-H-ST-EM1.
See README.md for the runs, results and limits.
"""
from __future__ import annotations
import argparse, json, math
from dataclasses import dataclass, asdict
from pathlib import Path
import numpy as np
from CSXCAD import ContinuousStructure
from CSXCAD.SmoothMeshLines import SmoothMeshLines
from openEMS import openEMS
from openEMS.physical_constants import C0, EPS0

Z_B, Z_IN2, Z_IN1, Z_T = 0.0, 0.1855, 1.2155, 1.401   # stackup dielectrics 0.1855 / 1.03 / 0.1855
R_PIN, R_PTFE, PIN_UP, EPS_PTFE = 0.635, 2.105, 0.5, 2.08
ZC = Z_T + PIN_UP
X0, X1, Y1, ZLO, ZHI = -18.0, 12.0, 15.0, -15.0, 19.0
METAL, PORT, PTFE, BLOCK, DIEL = 20, 12, 8, 5, 0

@dataclass(frozen=True)
class Cfg:
    name: str = "current"
    f0: float = 4.25e9
    fc: float = 3.75e9
    taper: bool = True
    cut_x: float | None = None       # In1 and In2 removed from here to the board edge
    cut_hw: float = 0.885            # half-width of that cutout
    cut_in2: bool = True
    top_gap: float | None = None     # top GND pour brought to this gap from the pad
    near_vias: bool = False          # stitching vias along the pad
    scale: float = 1.0               # mesh cell scale (smaller is finer)
    end: float = 1e-5
    excite: int = 1
    eps_scale: float = 1.0           # tolerance on both FR4 permittivities
    face: float = 0.06               # connector flange face, off the board edge

COMMITTED = dict(taper=False, cut_x=-3.7, cut_hw=1.6, cut_in2=False)   # the layout on the board now
BOTH_CUT = {**COMMITTED, "cut_in2": True}
PROPOSAL = dict(cut_x=-5.5, top_gap=0.25, near_vias=True)
BACK = dict(excite=2, f0=4.5e9, fc=2.5e9)                              # no DC content: a DC pulse rings on for ever
RUNS = {
    "original": {}, "original_fine": dict(scale=0.72), "original_reverse": BACK,
    "proposal": PROPOSAL, "proposal_fine": {**PROPOSAL, "scale": 0.72},
    "committed": COMMITTED, "committed_fine": {**COMMITTED, "scale": 0.72}, "committed_reverse": {**COMMITTED, **BACK},
    "committed_gap_0p25": {**COMMITTED, "face": 0.25},
    "vias_and_top_gnd_only": dict(top_gap=0.25, near_vias=True),
    "in1_cut_taper_kept": {**COMMITTED, "taper": True},
    "both_cut_taper_kept": dict(cut_x=-5.5), "both_cut_taper_kept_wide": dict(cut_x=-5.5, cut_hw=1.6),
    "both_cut_taper_kept_short": dict(cut_x=-3.7),
    "both_cut": BOTH_CUT, "both_cut_hw_0p885": {**BOTH_CUT, "cut_hw": 0.885}, "both_cut_hw_1p3": {**BOTH_CUT, "cut_hw": 1.3},
    "both_cut_hw_2p0": {**BOTH_CUT, "cut_hw": 2.0}, "both_cut_eps_plus_6pc": {**BOTH_CUT, "eps_scale": 1.06},
}
# GND vias from the board within the modelled area, relative to J4: (x - 185, y - 66.5)
VIAS = [(-8.3,.8),(-8.3,1.5),(-8.3,2.5),(-8.3,3.5),(-8.3,4.5),(-8.5,-1.0),(-9.2,-1.2),(-8.0,-1.6),(-7.5,-1.0),(-7.5,1.0),
 (-7.5,3.0),(-7.5,4.0),(-7.5,5.0),(-7.1,1.8),(-7.0,-1.7),(-6.6,-3.7),(-6.5,-1.0),(-6.5,1.1),(-6.1,-2.6),(-6.1,2.0),
 (-6.0,-1.7),(-5.6,-5.5),(-5.52,-1.1),(-5.5,1.3),(-5.4,-3.3),(-5.2,-4.2),(-5.0,-1.8),(-5.0,2.0),(-4.8,3.9),(-4.65,2.825),
 (-4.6,-2.8),(-4.4,-1.3),(-4.4,1.4),(-4.1,4.4),(-3.9,-4.2),(-3.0,4.4),(-2.8,-4.2),(-1.8,4.4),(-1.7,-4.2),(-.8,4.4),(-.7,-4.2),
 (-10,-1.4),(-10,1.4),(-11,-1.4),(-11,1.4),(-12,-1.4),(-12,1.4),(-13,-1.4),(-13,1.4)]
NEAR = [(x, s*1.3) for x in (-3.5,-2.8,-2.1,-1.4,-.75) for s in (-1, 1)]

def lines(cfg, fixed, limits, lo, hi):
    """Refine each (a, b, cell) region, then smooth the whole axis once."""
    out = sorted(set(round(v, 5) for v in fixed))
    for a, b, cell in limits:
        reg = [v for v in out if a <= v <= b]
        out = sorted(set(out) | set(np.round(SmoothMeshLines(reg, cell*cfg.scale, 1.4), 6)))
    return out

def build(cfg: Cfg):
    fdtd = openEMS(NrTS=250_000, EndCriteria=cfg.end)
    fdtd.SetGaussExcite(cfg.f0, cfg.fc)
    fdtd.SetBoundaryCond(["PML_8"]*6)
    csx = ContinuousStructure(); fdtd.SetCSX(csx)
    mesh = csx.GetGrid(); mesh.SetDeltaUnit(1e-3)
    s = cfg.scale
    # --- mesh: identical for every variant so that differences are geometry, not grid
    r = 0.06*s
    ed = lambda e: [e - r/3, e + 2*r/3]                  # thirds rule, metal towards zero
    ed_o = lambda e: [e - 2*r/3, e + r/3]                # metal away from zero
    yp = [0.0, *ed(.155), *ed(.635), *ed_o(.885), 2.15, 3.5]
    yf = sorted({-v for v in yp} | set(yp) | {-Y1, Y1})
    y = lines(cfg, yf, [(-.905,.905,.06),(-3.5,3.5,.18),(-Y1,Y1,.6)], -Y1, Y1)
    xf = [X0, -8.19, -5.5, -4.0, -3.64, -3.45, -0.5, -0.44+.0, 0.0, cfg.face, X1]
    x = lines(cfg, xf, [(-4.0,cfg.face,.16),(-8.19,cfg.face,.25),(X0,X1,.36)], X0, X1)
    t = max(3, round(3/s))
    zf = {ZLO, ZHI, -0.09, ZC-R_PTFE, ZC+R_PTFE, ZC, ZC+R_PIN}
    zf |= set(np.round(np.linspace(Z_IN1, Z_T, t+1), 6)) | set(np.round(np.linspace(Z_B, Z_IN2, max(2,t-1)+1), 6))
    z = lines(cfg, zf, [(Z_IN2,Z_IN1,.13),(Z_T,ZC+R_PIN,.11),(ZC-R_PTFE,ZC+R_PTFE,.18),(ZLO,ZHI,.7)], ZLO, ZHI)
    mesh.AddLine("x", x); mesh.AddLine("y", y); mesh.AddLine("z", z)
    mesh.SmoothMeshLines("all", C0/(cfg.f0+cfg.fc)/20*1e3*.7*s, 1.4)
    gx, gy = np.array(mesh.GetLines("x")), np.array(mesh.GetLines("y"))
    snap = lambda g, v: float(g[np.argmin(abs(g - v))])
    # --- dielectrics
    k = lambda e, td: 2*math.pi*5e9*EPS0*e*td
    pp = csx.AddMaterial("prepreg", epsilon=4.74*cfg.eps_scale, kappa=k(4.74,.02))
    core = csx.AddMaterial("core", epsilon=4.6*cfg.eps_scale, kappa=k(4.6,.02))
    for a, b in ((Z_B,Z_IN2),(Z_IN1,Z_T)): pp.AddBox([X0,-Y1,a],[0,Y1,b],priority=DIEL)
    core.AddBox([X0,-Y1,Z_IN2],[0,Y1,Z_IN1],priority=DIEL)
    # --- planes
    gnd = csx.AddMetal("gnd")
    def plane(zz, edge, cut):
        if cut is None: gnd.AddBox([X0,-Y1,zz],[edge,Y1,zz],priority=METAL); return
        gnd.AddBox([X0,-Y1,zz],[cut,Y1,zz],priority=METAL)
        for sg in (-1,1): gnd.AddBox([cut,sg*cfg.cut_hw,zz],[edge,sg*Y1,zz],priority=METAL)
    plane(Z_B, -.4, None); plane(Z_IN1, -.5, cfg.cut_x); plane(Z_IN2, -.5, cfg.cut_x if cfg.cut_in2 else None)
    # --- top pour, clearance 0.3 to the line, stopping at the keepout (X = -4) as on the board
    hw = lambda X: .155 if (not cfg.taper or X <= -8.19) else .155 + (X+8.19)/(8.19-3.41)*.48
    for sg in (-1,1):
        if cfg.taper: p = [(X0,.455),(-8.1,.455),(-4.0,.97)]
        else: p = [(X0,.455),(-4.0,.455)]
        if cfg.top_gap is None: p += [(-4.0,3.3),(-.4,3.3)]
        else: p += [(-3.9,.635+cfg.top_gap),(-.4,.635+cfg.top_gap)]
        p += [(-.4,Y1),(X0,Y1)]
        gnd.AddPolygon([[q[0] for q in p],[sg*q[1] for q in p]],"z",Z_T,priority=METAL)
        for zz in (Z_T, Z_B): gnd.AddBox([-4.14,sg*2.15,zz],[-.44,sg*3.5,zz],priority=METAL)
        gnd.AddBox([-4.65,sg*2.625,Z_T],[-2.3,sg*3.025,Z_T],priority=METAL)
        gnd.AddBox([-3.75,sg*2.365,Z_T],[cfg.face,sg*3.175,ZC+3.175],priority=METAL)     # connector legs
        gnd.AddBox([-3.75,sg*2.365,ZC-3.175],[cfg.face,sg*3.175,Z_B],priority=METAL)
    nv = 0
    for vx, vy in VIAS + (NEAR if cfg.near_vias else []):
        a, b = snap(gx,vx), snap(gy,vy); nv += 1
        gnd.AddBox([a,b,Z_B],[a,b,Z_T],priority=METAL)
    # --- signal
    sig = csx.AddMetal("sig")
    sig.AddBox([-9.0,-.155,Z_T],[-3.5,.155,Z_T],priority=METAL)
    sig.AddBox([-3.64,-.635,Z_T],[-.44,.635,Z_T],priority=METAL)
    if cfg.taper:
        P = [(-8.19,.155),(-3.5,.62),(-3.31,.635)]; q = P + [(a,-b) for a,b in reversed(P)]
        sig.AddPolygon([[v[0] for v in q],[v[1] for v in q]],"z",Z_T,priority=METAL)
    th0 = math.asin(PIN_UP/R_PIN); ang = np.linspace(-th0, math.pi+th0, 41)               # pin, flat on the pad
    sig.AddLinPoly([R_PIN*np.cos(ang), ZC+R_PIN*np.sin(ang)],"x",-3.45,cfg.face+3.45,priority=METAL)
    # --- connector body and ports
    body = csx.AddMetal("body"); ptfe = csx.AddMaterial("ptfe", epsilon=EPS_PTFE)
    body.AddBox([cfg.face,-3.175,ZC-3.175],[X1,3.175,ZC+3.175],priority=BLOCK)
    msl = fdtd.AddMSLPort(1, sig, [X0,-.155,Z_T],[-9.0,.155,Z_IN1],"x","z",excite=float(cfg.excite==1),
                          FeedShift=3.8,MeasPlaneShift=7.0,priority=METAL)
    from openEMS.ports import CoaxialPort
    coax = CoaxialPort(csx,2,body,ptfe,[X1,0,ZC],[cfg.face,0,ZC],"x",R_PIN,R_PTFE,3.0,
                       excite=float(cfg.excite==2),FeedShift=3.6,MeasPlaneShift=7.0,priority=PORT)
    n = [len(mesh.GetLines(a)) for a in "xyz"]
    print(cfg.name,"mesh",n,f"{np.prod(n)/1e6:.2f} Mcells, min cell",[round(float(min(np.diff(mesh.GetLines(a)))),4) for a in "xyz"],"vias",nv)
    return fdtd, msl, coax

def post(cfg, msl, coax, path):
    f = np.linspace(.6e9, 7.8e9, 361)
    for p in (msl, coax): p.CalcPort(str(path), f)
    P = [msl, coax]; e = cfg.excite-1
    z = [np.real(p.Z_ref)*np.ones_like(f) for p in P]
    inc = P[e].uf_inc/np.sqrt(z[e])
    b = np.array([p.uf_ref/np.sqrt(zz) for p,zz in zip(P,z)])
    out = b/inc
    leak = P[1-e].uf_inc/np.sqrt(z[1-e])/inc
    np.savez(path/"res.npz", f=f, s=out, z1=P[0].Z_ref, z2=P[1].Z_ref, leak=leak)
    for g in (1e9,2.4e9,4e9,5.8e9,6.4e9):
        i = int(np.argmin(abs(f-g)))
        r_, t_ = out[e,i], out[1-e,i]
        print(f"{cfg.name:<26}{g/1e9:4.1f} GHz  RL {-20*np.log10(abs(r_)):6.2f} dB  IL {-20*np.log10(abs(t_)):5.2f} dB  "
              f"power sum {abs(r_)**2+abs(t_)**2:.3f}  Zline {z[0][i]:.1f}  Zcoax {z[1][i]:.1f}  end reflection {20*np.log10(abs(leak[i])):.0f} dB")

if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__); a.add_argument("run", choices=RUNS)
    a.add_argument("--out", help="default: runs/<run> next to this script")
    a.add_argument("--setup-only", action="store_true"); a.add_argument("--post-only", action="store_true")
    a.add_argument("--threads", type=int, default=5)
    o = a.parse_args()
    cfg = Cfg(**{"name": o.run, **RUNS[o.run]})
    path = Path(o.out or Path(__file__).parent/"runs"/o.run).resolve(); path.mkdir(parents=True, exist_ok=True)
    (path/"cfg.json").write_text(json.dumps(asdict(cfg)))
    fdtd, msl, coax = build(cfg)
    fdtd.Write2XML(str(path/"sim.xml"))
    if not o.setup_only:
        if not o.post_only: fdtd.Run(str(path), cleanup=False, numThreads=o.threads)
        post(cfg, msl, coax, path)
