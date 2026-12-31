// ============================================
// Project: radar-synth enclosure
// Description: two-part screw-together box for the LMX2572EVM radar synth board
// Frame: origin at the board centre, z = 0 at the board underside.
//        x = Xkicad - 160, y = 79 - Ykicad
// ============================================
include <printable-lib.scad>
use <stroke-font.scad>

// --- What to output ---
part = "assembly";      // [assembly, exploded, base, lid, base_print, lid_print, lid_face, lid_body]

// --- How it is made ---
// fdm: filament printer at home. mjf: nylon PA12 from a print service, one color,
// no supports, parts within 0.3 mm. Nothing that touches the board differs.
process = "fdm";        // [fdm, mjf]
mjf = process == "mjf";

// --- Colors (preview only, see README for the filament swap) ---
face_color = "#0C65A7"; // first layers of the lid
lid_color = "#F5F8FA";  // rest of the lid, shows through the logo and labels
base_color = "#0C65A7";
nylon_color = "#6E7073";

// --- Print ---
layer = 0.2;            // match the slicer: mating faces land on whole layers
skin_layers = 3;        // lid layers printed in the face color

// --- Board (from radar-synth.kicad_pcb) ---
board = [50, 56, 1.526];
hole_pos = [21, 24];    // mounting holes at +/- these
tab_r = 4;              // mounting tab corner radius

// --- Connectors and controls (from the board's 3D models) ---
sma_z = 2.035;          // barrel axis height
sma_body = 6.36;        // square body, and thread diameter
sma_y_left = [12.5];            // J3
sma_y_right = [12.5, -12.5];    // J4, J5
usb_j6_y = -6.1;        // USB-C and J6 share one window
usb_z = 4.15;           // USB-C shell centre
usb_top = 5.75;         // tallest part on the top side
j6_bottom = -4.31;      // deepest part on the underside
reset_pos = [-23.3, -11.94];    // XIAO "R"
boot_pos = [-23.3, -0.08];      // XIAO "B"
led_pos = [-21.5, -17.8];       // D2

// --- Box ---
wall = 2.6;             // [mm] split into two 1.2 laps plus clearance
floor_t = 2;
lid_t = 2;
board_gap = 0.5;        // [mm] board edge to wall, per side
under_gap = 1;          // [mm] below J6, at least
usb_plug = [13.2, 7.5]; // [mm] window for the USB cable's plug body
lap_h = 1.6;
lap_t = mjf ? 1.1 : 1.2;
lap_wall_min = mjf ? 1.0 : min_wall;
seam_gap = mjf ? 0.5 : 0.2;         // at least; the lid clamps the board, not the rim

// --- M2.5 x 12 socket head screws, M2.5 hex nuts ---
screw_len = 12;
screw_d = mjf ? 3.0 : 2.9;   // free fit for M2.5
head_d = 5.0;           // 4.5 head
head_depth = 4.4;       // recess from the lid face to under the head
nut_af = 5.0;
nut_t = 2.0;
nut_pocket = 4;         // recess from the underside to the nut seat
post_r = 4.4;

// --- SMA coupling nut relief ---
nut_relief_d = 11;

// --- Lid openings, logo and labels ---
button_d = 2.4;         // paper clip
led_d = 3;
vent = [1.8, 15];
vent_pitch = 3.4;
vent_count = 8;
vent_x = 8;             // over the LMX2572
end_vent_h = 4.4;       // slots in the end walls of the base, for the LT3045 under the board
logo_h = 17.5;
logo_pos = [0, -17.6];
title = [4.4, 2.2];     // letter height, width between stroke centers
label = [4, 1.9];
mark_d = mjf ? 5.8 : 5.6;           // [mm] rings around the button holes
mark_line = mjf ? 0.8 : 0.7;
mark_tie = mjf ? 0 : 0.8;         // [mm] two gaps in each ring, so its middle does not print loose
text_line = mjf ? 0.8 : 0.65;   // [mm] groove width of the labels
text_tie = mjf ? 0 : 0.7;       // [mm] stencil gaps, only needed on a print bed
text_edge = 3;          // [mm] labels to the lid edge

$fn = 64;

// --- Derived ---
inner = [board[0] + 2*board_gap, board[1] + 2*board_gap];
outer = [inner[0] + 2*wall, inner[1] + 2*wall];
inner_r = tab_r + board_gap;
outer_r = inner_r + wall;
// Heights count in whole layers from the bed face of each part, and the board
// seats (z = 0 in the base, z = board[2] in the lid) are whole layers too.
function layers_up(h) = ceil(h/layer - eps) * layer;
skin = skin_layers * layer;     // also the edge chamfer
art_depth = mjf ? 0.8 : skin;   // logo and labels
window_top = usb_z + usb_plug[1]/2;
z_bot = -layers_up(floor_t + under_gap - j6_bottom);
z_top = board[2] + layers_up(window_top + 0.5 + lid_t - board[2]);
floor_top = z_bot + floor_t;
ceiling = z_top - lid_t;
split = z_bot + layers_up(sma_z - z_bot) - layer;
lid_rim = z_top - layers_up(z_top - split - seam_gap) + layer;
lap_top = split + lap_h;
nut_seat = z_bot + nut_pocket;
head_seat = z_top - head_depth;
lap_gap = mjf ? 0.35 : fit_clearance("loose") / 2;   // per side
nut_pocket_af = nut_af + (mjf ? 0.3 : fit_clearance("close"));   // holds the nut while you assemble
sma_slot = sma_body + 0.64;
relief_x = inner[0]/2 + lap_t + lap_gap/2;   // inside the lap gap, never on a lap face
post_step = lid_rim + 0.3;   // above the rim, never on its plane
screw_tip = head_seat - screw_len;

assert(wall >= 2*lap_t + lap_gap - eps, "wall too thin for the lap joint");
assert(process == "fdm" || process == "mjf", "process must be fdm or mjf");
assert(lap_t >= lap_wall_min && wall - lap_t - lap_gap >= lap_wall_min - eps, "lap below minimum wall");
assert(lid_t - art_depth >= 1.2 - eps, "lid too thin under the logo");
assert((mark_d - button_d)/2 - mark_line >= 0.84 - eps, "solid ring at the button hole too thin to print");
assert(floor_top + end_vent_h <= -2*layer, "end vents reach the board");
assert((vent_count - 1)/2 * vent_pitch + vent[0]/2 + min_wall <= hole_pos[0] - post_r, "end vents reach the posts");
assert(ceiling > usb_top, "lid hits the USB shell");
assert(lid_rim - split >= seam_gap - eps, "lid would close on the rim");
assert(screw_tip < nut_seat - nut_t, "screw does not pass through the nut");
assert(screw_tip > z_bot, "screw sticks out of the base");
assert(post_r - nut_pocket_af/2/cos(30) >= min_wall, "nut pocket wall too thin");
echo(outer_size=[outer[0], outer[1], z_top - z_bot], z_bot=z_bot, z_top=z_top,
     profile_measured=profile_measured);

// --- Main ---
if (part == "base") base();
else if (part == "lid") lid();
else if (part == "lid_face") lid_face();
else if (part == "lid_body") lid_body();
else if (part == "base_print") translate([0, 0, -z_bot]) base();
else if (part == "lid_print") translate([0, 0, z_top]) rotate([180, 0, 0]) lid();
else {
    color(mjf ? nylon_color : base_color) base();
    translate([0, 0, part == "exploded" ? 25 : 0]) lid_in_color();
}

// --- Parts ---
module base() {
    difference() {
        union() {
            difference() {
                shell_solid(z_bot, lap_top, bed_low = true);
                translate([0, 0, floor_top]) prism(inner, inner_r, 50);
                // outer half of the wall carries on above the split
                translate([0, 0, split])
                    prism(outer - 2*[lap_t, lap_t], outer_r - lap_t, 50);
            }
            // check_scad: allow sculptor-violation -- posts belong inside the hollow; the cuts follow
            posts(floor_top - eps, 0);
        }
        openings();
        end_vents();
        at_holes() {
            translate([0, 0, z_bot - 1]) cylinder(d = screw_d, h = 50);
            translate([0, 0, z_bot - eps]) hex(nut_pocket + eps);
            translate([0, 0, z_bot - eps]) hex(skin, flare = skin);
            bridge_steps(nut_seat, 1) hex(1);
        }
    }
}

module lid() {
    difference() {
        union() {
            difference() {
                shell_solid(lid_rim, z_top, bed_low = false);
                translate([0, 0, ceiling - 50]) prism(inner, inner_r, 50);
                // recess that drops over the base's rim
                translate([0, 0, lap_top - 50 + seam_gap]) difference() {
                    prism(outer + [2, 2], outer_r + 1, 50);
                    translate([0, 0, -1])
                        prism(outer - 2*(lap_t + lap_gap)*[1, 1],
                              outer_r - lap_t - lap_gap, 52);
                }
            }
            // check_scad: allow sculptor-violation -- posts belong inside the hollow; the cuts follow
            posts(board[2], post_step + eps, inset = 2*lap_gap);
            posts(post_step, ceiling + eps);
            for (p = [reset_pos, boot_pos]) translate([p[0], p[1], usb_top + 0.7])
                cylinder(d = button_d + 2*min_wall, h = ceiling - usb_top);
        }
        openings();
        at_holes() {
            translate([0, 0, -1]) cylinder(d = screw_d, h = 50);
            translate([0, 0, head_seat]) cylinder(d = head_d, h = 50);
            bridge_steps(head_seat, -1) cylinder(d = head_d, h = 1);
        }
        for (p = [reset_pos, boot_pos])
            translate([p[0], p[1], 0]) cylinder(d = button_d, h = 50);
        translate([led_pos[0], led_pos[1], 0]) cylinder(d = led_d, h = 50);
        vents();
        translate([0, 0, z_top - art_depth]) linear_extrude(art_depth + 1) { logo(); labels(); button_marks(); }
    }
}

// --- Cut-outs shared by both halves ---
module openings() {
    for (y = sma_y_left) sma_cut(-1, y);
    for (y = sma_y_right) sma_cut(1, y);
    translate([-outer[0]/2 - 1, usb_j6_y - usb_plug[0]/2, floor_top])
        cube([1 + wall + eps, usb_plug[0], window_top - floor_top]);
}

module sma_cut(side, y) {
    translate([side * (inner[0]/2 + wall/2), y, sma_z])
        cube([wall + 2, sma_slot, sma_slot], center = true);
    translate([side * relief_x, y, sma_z]) rotate([0, side * 90, 0])
        cylinder(d = nut_relief_d, h = wall + 1);
}

module vents() {
    for (i = [0 : vent_count - 1])
        translate([vent_x + (i - (vent_count - 1)/2) * vent_pitch, 0, ceiling - 1])
            linear_extrude(lid_t + 2) rounded_rect_2d(vent, r = vent[0]/2 - eps);
}

// Air path under the board. In the end walls, not the floor, so a table cannot block it.
module end_vents() {
    for (i = [0 : vent_count - 1])
        translate([(i - (vent_count - 1)/2) * vent_pitch - vent[0]/2, -outer[1]/2 - 1, floor_top])
            cube([vent[0], outer[1] + 2, end_vent_h]);
}

// --- Lid artwork (2D), cut through the face color ---
// RadarFlow single-color mark, unchanged from radar-flow/apps/www/public/brand.
module logo() {
    translate(logo_pos) resize([0, logo_h], auto = true)
        import("radarflow-mark-mono.svg", center = true, convexity = 10);
}

module labels() {
    edge = outer[0]/2 - text_edge;
    lid_text("RF SYNTH", [0, hole_pos[1]], title, "center");
    lid_text("REF IN", [-edge, sma_y_left[0]], label, "left");
    lid_text("RFA", [edge, sma_y_right[0]], label, "right");
    lid_text("RFB", [edge, sma_y_right[1]], label, "right");
}

// The XIAO's own letters, B for boot and R for reset, each beside a ringed hole.
module button_marks() {
    for (b = [["B", boot_pos], ["R", reset_pos]]) {
        translate(b[1]) ring();
        lid_text(b[0], b[1] + [mark_d/2 + 1, 0], label, "left");
    }
}

module ring() {
    difference() {
        circle(d = mark_d);
        circle(d = mark_d - 2*mark_line);
        if (mark_tie > 0) square([mark_tie, mark_d + 1], center = true);
    }
}

module lid_text(txt, pos, size, halign) {
    translate(pos) stroke_text(txt, size[0], size[1], stroke = text_line, tie = text_tie, halign = halign);
}

// The lid split where the filament changes.
module lid_in_color() {
    if (mjf) color(nylon_color) lid();
    else {
        color(face_color) lid_face();
        color(lid_color) lid_body();
    }
}

module lid_face() { intersection() { lid(); face_slab(); } }
module lid_body() { difference() { lid(); face_slab(); } }

module face_slab() {
    // eps up, so the floor of the logo takes the lid color
    translate([-50, -50, z_top - skin + eps]) cube([100, 100, 10]);
}

// --- Building blocks ---
module prism(size, r, h) { linear_extrude(h) rounded_rect_2d(size, r = r); }

// Outer block with a chamfer on the edge that sits on the print bed.
module shell_solid(z0, z1, bed_low) {
    small = outer - 2*[skin, skin];
    hull() {
        translate([0, 0, z0 + (bed_low ? skin : 0)])
            prism(outer, outer_r, z1 - z0 - skin);
        translate([0, 0, z0]) prism(bed_low ? small : outer,
                                    bed_low ? outer_r - skin : outer_r, eps);
        translate([0, 0, z1 - eps]) prism(bed_low ? outer : small,
                                          bed_low ? outer_r : outer_r - skin, eps);
    }
}

module at_holes() {
    for (sx = [-1, 1], sy = [-1, 1])
        translate([sx * hole_pos[0], sy * hole_pos[1], 0]) children();
}

// Corner posts, filled out to the walls so no thin gap is left behind them.
// inset keeps the lid's post tips clear of the base wall they drop inside.
module posts(z0, z1, inset = -0.2) {
    translate([0, 0, z0]) linear_extrude(z1 - z0) intersection() {
        rounded_rect_2d(inner - 2*[inset, inset], r = inner_r - inset);
        for (sx = [-1, 1], sy = [-1, 1])
            translate([sx * hole_pos[0], sy * hole_pos[1]]) scale([sx, sy]) {
                circle(r = post_r);
                translate([0, -post_r]) square([10, 10 + post_r]);
                translate([-post_r, 0]) square([10 + post_r, 10]);
            }
    }
}

module hex(h, flare = 0) {
    cylinder(d1 = nut_pocket_af / cos(30) + flare, d2 = nut_pocket_af / cos(30), h = h, $fn = 6);
}

// Two one-layer steps that let a hole print above a wider pocket without support.
// Nylon powder needs none, so its nut and screw seats stay flat.
module bridge_steps(z, dir) {
    if (!mjf) translate([0, 0, z]) scale([1, 1, dir]) {
        translate([0, 0, -eps]) intersection() {
            children();
            translate([-10, -screw_d/2, 0]) cube([20, screw_d, layer + eps]);
        }
        translate([-screw_d/2, -screw_d/2, 0]) cube([screw_d, screw_d, 2*layer]);
    }
}
