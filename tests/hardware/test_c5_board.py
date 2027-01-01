"""Connections that matter on the ESP32-C5 common-clock board, read from its schematic."""

import shutil
from pathlib import Path

import pytest
from hardware.netlist import Netlist, children, first, load, parse

pytestmark = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")

HARDWARE = Path(__file__).parents[2] / "hardware"
REV2 = HARDWARE / "radar-synth.kicad_sch"
BOARD = HARDWARE / "radar-synth-c5" / "radar-synth-c5.kicad_sch"
FOOTPRINTS = HARDWARE / "lib" / "footprints.pretty"


@pytest.fixture(scope="module")
def n() -> Netlist:
    return load(BOARD)


def test_rev2_reader():
    """The reader gives known answers for a board that exists."""
    rev2 = load(REV2)
    assert rev2.pins("/controller/lmx2572.ce") == {("R14", "2"), ("U2", "1"), ("U3", "3")}
    assert not rev2.fitted("C24")
    assert rev2.fitted("C25")


def test_lmx_circuit_unchanged(n):
    for ref, value in {"C25": "15n", "C27": "2200p", "R15": "330R", "R16": "0R", "R17": "0R"}.items():
        assert n.value(ref) == value
        assert n.fitted(ref)
    assert not any(n.fitted(ref) for ref in ("C24", "C26", "R5", "C17"))


def pads(name: str) -> list:
    return children(parse((FOOTPRINTS / f"{name}.kicad_mod").read_text()), "pad")


def at(pad: list) -> tuple[float, float]:
    return tuple(float(v) for v in children(pad, "at")[0][1:3])


def size(pad: list) -> tuple[float, float]:
    return tuple(float(v) for v in children(pad, "size")[0][1:3])


def test_c5_footprint():
    """Espressif's land pattern: pads centred 2.95 mm out, nine 1.3 mm openings in a 4.7 mm centre."""
    all_pads = pads("ESP32-C5_QFN-LGA-48")
    copper = {p[1]: p for p in all_pads if "F.Cu" in children(p, "layers")[0] and p[2] == "smd"}
    assert set(copper) == {str(i) for i in range(1, 50)}
    assert at(copper["1"]) == (-2.95, -2.2)
    assert at(copper["12"]) == (-2.95, 2.2)
    assert at(copper["13"]) == (-2.2, 2.95)
    assert at(copper["48"]) == (-2.2, -2.95)
    assert size(copper["49"]) == (4.7, 4.7)
    paste = [p for p in all_pads if children(p, "layers")[0][1:] == ["F.Paste"]]
    assert len(paste) == 9


def test_diplexer_footprint():
    """Mini-Circuits PL-441: 0.36 x 1.00 mm pads, 0.66 mm pitch, 2.80 mm overall."""
    copper = {p[1]: p for p in pads("DPGE-252-492R")}
    assert {k: at(p) for k, p in copper.items()} == {
        "1": (-0.66, 0.9), "2": (0.0, 0.9), "3": (0.66, 0.9), "4": (0.66, -0.9), "5": (0.0, -0.9), "6": (-0.66, -0.9),
    }
    assert all(size(p) == (0.36, 1.0) for p in copper.values())


def signal(net: str) -> str:
    return net.rsplit("/")[-1]


def part(n: Netlist, ref: str, value: str, a: str, b: str, *, fitted: bool = True) -> None:
    """A two-pin part has this value and joins these two signals, either way round."""
    assert n.value(ref) == value, ref
    assert {signal(n.net(ref, "1")), signal(n.net(ref, "2"))} == {a, b}, ref
    assert n.fitted(ref) is fitted, ref


def two_pin(n: Netlist, net: str, prefix: str) -> set[str]:
    return {ref for ref, _ in n.pins(net) if ref.startswith(prefix)}


# Power and reset


def test_each_5v_input_has_its_own_diode(n):
    """USB-C and J6 cannot drive each other: both reach 5V only through a diode, cathode on 5V."""
    assert signal(n.net("D1", "1")) == signal(n.net("D3", "1")) == "5V"
    assert n.net("D3", "2") == n.net("J8", "A4") == n.net("J8", "B9")
    assert n.net("D1", "2") == n.net("FB1", "2")
    assert n.net("FB1", "1") == n.net("J6", "1")
    for side in (n.net("D1", "2"), n.net("D3", "2"), n.net("J6", "1")):
        assert not {r for r, _ in n.pins(side)} & {"U8", "U10", "U11"}


def test_regulators(n):
    for ref, out in {"U10": "3V3", "U11": "3V3_CLK"}.items():
        assert {signal(n.net(ref, p)) for p in ("1", "3")} == {"5V"}
        assert signal(n.net(ref, "5")) == out
    assert signal(n.net("U8", "1")) == "5V"
    assert signal(n.net("U8", "10")) == "3V3_RF"
    assert signal(n.net("U8", "3")) == "rf_en"
    part(n, "R31", "100k", "rf_en", "GND")
    assert n.value("R32") == "33k"


def test_reset_waits_for_both_supplies(n):
    assert signal(n.net("U12", "5")) == "3V3"
    assert signal(n.net("U13", "5")) == "3V3_CLK"
    assert n.net("U12", "1") == n.net("U13", "1") == n.net("U3", "7")
    assert signal(n.net("U3", "7")) == "mcu_reset_n"
    part(n, "R49", "10k", "3V3", "mcu_reset_n")
    part(n, "C53", "1n", "mcu_reset_n", "GND")  # the supervisors may sink only 5 mA
    for ref, chip in {"R50": "U12", "R51": "U13"}.items():  # CT to VDD through 40k to 200k selects 300 ms
        assert n.value(ref) == "100k"
        assert {n.net(ref, "1"), n.net(ref, "2")} == {n.net(chip, "4"), n.net(chip, "6")}
    assert {n.net("SW1", "1"), n.net("SW1", "2")} == {n.net("U12", "3"), "GND"}


# Clock


def test_one_oscillator_clocks_both_chips(n):
    part(n, "R30", "1R5", "3V3_CLK", signal(n.net("U5", "4")))
    assert {n.net("R22", "1"), n.net("R22", "2")} == {n.net("U5", "3"), n.net("U14", "1")}
    assert n.net("U14", "3") == n.net("R40", "1")
    assert n.value("R40") == "180R"
    part(n, "R41", "100R", signal(n.net("R40", "2")), "GND")
    assert {n.net("C50", "1"), n.net("C50", "2"), n.net("U3", "5")} == {n.net("R40", "2"), n.net("R57", "1"), n.net("R57", "2")}
    assert n.value("C50") == "22p"
    assert {n.net("R36", "1"), n.net("R36", "2")} == {n.net("U14", "8"), n.net("U15", "1")}
    assert {n.net("R38", "1"), n.net("R38", "2")} == {n.net("U15", "3"), n.net("C16", "1")}
    assert all(n.fitted(r) for r in ("R22", "R30", "R36", "R38", "R40", "R41", "R57", "C50", "C16"))
    assert n.net("TP1", "1") == n.net("C16", "1")


def test_buffer_supplies_and_enables(n):
    assert signal(n.net("U14", "6")) == signal(n.net("U14", "2")) == "3V3_CLK"
    assert signal(n.net("U15", "6")) == "3V3_RF"
    assert n.net("U15", "2") == n.net("U3", "34")


def test_j3_is_output_or_input_never_both(n):
    j3 = n.net("C31", "2")
    assert {n.net("C31", "1")} == {n.net("J3", "1")}
    assert {n.net("R23", "1"), n.net("R23", "2")} == {n.net("U14", "5"), j3}
    assert {n.net("R21", "1"), n.net("R21", "2")} == {n.net("U7", "1"), j3}
    assert {n.net("R24", "1"), n.net("R24", "2")} == {n.net("U7", "4"), n.net("U14", "1")}
    assert n.fitted("R23")
    assert not n.fitted("R21")
    assert not n.fitted("R24")


def test_squarer_is_off_until_it_is_used(n):
    """U7 has no input as built, so it gets no supply either."""
    part(n, "R42", "0R", "3V3_CLK", signal(n.net("U7", "5")), fitted=False)
    assert n.net("U7", "6") == n.net("U7", "5")


def test_buffer_b_bypass_is_not_fitted(n):
    assert {n.net("R37", "1"), n.net("R37", "2")} == {n.net("U14", "8"), n.net("C16", "1")}
    assert not n.fitted("R37")


def test_crystal_is_only_a_fallback(n):
    crystal = {ref for net in (n.net("U3", "4"), n.net("Y1", "1")) for ref, _ in n.pins(net)} - {"U3"}
    assert crystal
    assert not any(n.fitted(ref) for ref in crystal)


def test_rev2_clock_parts_are_gone(n):
    assert not n.refs() & {"U4", "U6", "R18", "R19", "R20", "R25", "R26"}


# Controller

C5_PINS = {
    "9": "sync_gpio", "10": "lmx2572.rampclk", "14": "lmx2572.muxout", "15": "lmx2572.sck", "16": "lmx2572.sdi",
    "17": "lmx2572.rampdir", "18": "lmx2572.sysreffreq", "19": "lmx2572.csb", "33": "rf_en", "34": "lmx_clk_en",
    "35": "lmx2572.ce", "37": "led_n", "38": "boot_n",
}  # fmt: skip
U2_PINS = {
    "1": "35", "16": "15", "17": "16", "20": "14", "24": "19", "28": "18", "30": "10", "32": "17",
}  # U2 pin: U3 pin  # fmt: skip


def test_c5_pins(n):
    assert {p: signal(n.net("U3", p)) for p in C5_PINS} == C5_PINS
    for lmx, c5 in U2_PINS.items():
        assert n.net("U2", lmx) == n.net("U3", c5)


def test_c5_unused_pins(n):
    for pin in ("25", "26", "27", "28", "30", "31", "32"):
        assert n.pins(n.net("U3", pin)) == {("U3", pin)}
    flash_supply = two_pin(n, n.net("U3", "29"), "C")
    assert len(flash_supply) == 1
    assert not n.fitted(*flash_supply)
    for pin in ("12", "13", "36"):
        assert {ref[:2] for ref, _ in n.pins(n.net("U3", pin))} == {"U3", "TP"}


def test_mtms_can_be_pulled_either_way(n):
    """MTMS chooses a 40 or 48 MHz clock in download mode. The level is not yet known, so neither is fitted."""
    mtms = signal(n.net("U3", "11"))
    part(n, "R55", "10k", "3V3", mtms, fitted=False)
    part(n, "R56", "10k", mtms, "GND", fitted=False)
    assert n.pins(n.net("U3", "11")) == {("U3", "11"), ("TP3", "1"), ("R55", "2"), ("R56", "1")}


def test_nothing_powers_the_lmx_through_its_pins(n):
    """With 3V3_RF off, no resistor may pull an LMX2572 line up to a supply that is still on."""
    for pin in (*U2_PINS, "5"):
        for ref in two_pin(n, n.net("U2", pin), "R"):
            assert {signal(n.net(ref, "1")), signal(n.net(ref, "2"))}.isdisjoint({"3V3", "3V3_CLK", "5V"}), ref
    part(n, "R14", "10k", "lmx2572.ce", "GND")
    part(n, "R39", "100k", "lmx_clk_en", "GND")
    assert {signal(n.net(u, "5")) for u in ("U16", "U17")} == {"3V3_RF"}


def test_uart_usb_boot_and_led(n):
    assert {n.net("R3", "1"), n.net("R3", "2")} == {n.net("U3", "20"), n.net("J6", "3")}
    assert n.value("R3") == "499R"
    assert {n.net("R4", "1"), n.net("R4", "2")} == {n.net("U3", "21"), n.net("J6", "4")}
    for ref, c5, usb in (("R45", "22", ("A7", "B7")), ("R46", "23", ("A6", "B6"))):
        assert n.value(ref) == "22R"
        outer = ({n.net(ref, "1"), n.net(ref, "2")} - {n.net("U3", c5)}).pop()
        assert {n.net("J8", p) for p in usb} == {outer}
        assert "U18" in {r for r, _ in n.pins(outer)}
    for ref, pin in {"R47": "A5", "R48": "B5"}.items():
        part(n, ref, "5K1", signal(n.net("J8", pin)), "GND")
    part(n, "R43", "10k", "3V3", "boot_n")
    assert {n.net("SW2", "1"), n.net("SW2", "2")} == {n.net("U3", "38"), "GND"}
    assert n.net("D2", "1") == n.net("U3", "37")


DECOUPLING = {  # U3 pin: capacitor values in Figure 8-2 of the MINI-1 data sheet
    "1": {"0.6p", "1.0p", "10u"}, "3": {"0.6p", "1.0p", "10u"}, "6": {"1u"}, "8": {"1u"}, "24": {"100n"},
    "39": {"100n"}, "44": {"10n", "100n"}, "45": {"10n", "100n"}, "46": {"1u"},
}  # fmt: skip


def test_c5_supplies(n):
    for pin, values in DECOUPLING.items():
        net = n.net("U3", pin)
        assert signal(net) == "3V3"
        assert values <= {n.value(r) for r in two_pin(n, net, "C") if n.fitted(r)}
    assert n.net("U3", "40") == n.net("U3", "41")
    part(n, "L1", "2.4n", "3V3", signal(n.net("U3", "40")))
    assert all(n.net("U3", p) == "GND" for p in ("2", "43", "47", "49"))


# Radio input


def test_radio_combines_both_bands_onto_j7(n):
    """Each port has its own shunt, series, shunt network, tuned later."""
    networks = {"R52": (("U3", "48"), ("U19", "4")), "R53": (("U3", "42"), ("U19", "6")), "R54": (("U19", "2"), ("J7", "1"))}
    for series, (near, far) in networks.items():
        assert {n.net(series, "1"), n.net(series, "2")} == {n.net(*near), n.net(*far)}
        assert n.value(series) == "0R"
        assert n.fitted(series)
        for end in (near, far):
            shunts = two_pin(n, n.net(*end), "C")
            assert shunts
            assert not any(n.fitted(ref) for ref in shunts)


def test_no_lmx_output_reaches_the_radio(n):
    radio = {ref for pin in (("U3", "48"), ("U3", "42"), ("U19", "2"), ("J7", "1")) for ref, _ in n.pins(n.net(*pin))}
    assert not radio & {"U2", "J4", "C20", "C21", "C22", "C23"}
    assert n.net("J4", "1") == n.net("C21", "2")


def test_unused_output_b_is_terminated(n):
    """Output B has no connector. Both halves still see 50 ohms in case firmware turns it on."""
    assert not n.pins("/lmx2572_rf_pll_synth/rf_out_b_p") & {("J5", "1")}
    for pin, blocking, load_ref in (("18", "C22", "R7"), ("19", "C23", "R58")):
        assert n.net("U2", pin) == n.net(blocking, "1")
        assert n.pins(n.net("U2", pin)) == {("U2", pin), (blocking, "1")}
        assert {ref for ref, _ in n.pins(n.net(blocking, "2"))} == {blocking, load_ref}
        part(n, load_ref, "49R9", signal(n.net(blocking, "2")), "GND")


# SYNC


def test_sync_is_retimed(n):
    raw = n.net("U16", "1")
    assert {n.net("R12", "1"), n.net("R12", "2")} == {n.net("U3", "9"), raw}
    assert {n.net("R13", "1"), n.net("R13", "2")} == {n.net("U1", "4"), raw}
    assert n.fitted("R12")
    assert not n.fitted("R13")
    part(n, "R35", "100k", signal(raw), "GND")
    assert n.net("U16", "2") == n.net("U15", "8")
    assert n.net("U16", "4") == n.net("U17", "2")
    assert {n.net("R33", "1"), n.net("R33", "2")} == {n.net("U17", "4"), n.net("U2", "5")}
    assert n.value("R33") == "220R"
    part(n, "C51", "33p", signal(n.net("U2", "5")), "GND")
    assert {n.net("R34", "1"), n.net("R34", "2")} == {raw, n.net("U2", "5")}
    assert not n.fitted("R34")


# Shield cans


@pytest.mark.parametrize(
    ("ref", "footprint", "outside"),
    [("SH1", "Shield_16.6x20.5mm", (16.6, 20.5)), ("SH2", "Shield_22.9x13.0mm", (22.9, 13.0))],
)
def test_shield_can(n, ref, footprint, outside):
    """A grounded ring of solder lands, with two openings for the traces that cross it on the top layer."""
    assert signal(n.net(ref, "1")) == "GND"
    lands = pads(footprint)
    assert {p[1] for p in lands} == {"1"}
    edges = [(at(p)[i] - size(p)[i] / 2, at(p)[i] + size(p)[i] / 2) for i in (0, 1) for p in lands]
    half = len(lands)
    for axis, total in enumerate(outside):
        part_edges = edges[axis * half : (axis + 1) * half]
        assert max(e[1] for e in part_edges) - min(e[0] for e in part_edges) == pytest.approx(total, abs=0.002)
