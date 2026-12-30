// ============================================
// Project: radar-synth enclosure
// Description: two-part screw-together box for the LMX2572EVM radar synth board
// Frame: origin at the board centre, z = 0 at the board underside.
//        x = Xkicad - 160, y = 79 - Ykicad
// ============================================
include <printable-lib.scad>

// --- What to output ---
part = "assembly";      // [assembly, exploded, base, lid, base_print, lid_print]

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
button_pos = [[-23.3, -11.94], [-23.3, -0.08]];  // XIAO boot and reset
led_pos = [-21.5, -17.8];                        // D2
pll_pos = [8, 0];
esp_pos = [-12.9, -6];

// --- Box ---
wall = 2.6;             // [mm] split into two 1.2 laps plus clearance
floor_t = 2;
lid_t = 2;
board_gap = 0.5;        // [mm] board edge to wall, per side
under_gap = 1;          // [mm] below J6
usb_plug = [13.2, 7.5]; // [mm] window for the USB cable's plug body
lap_h = 1.5;
lap_t = 1.2;
seam_gap = 0.2;         // lid clamps the board, not the rim
chamfer = 0.6;          // bed-side edges

// --- M2.5 x 12 socket head screws, M2.5 hex nuts ---
screw_len = 12;
screw_d = 2.9;          // free fit for M2.5
head_d = 5.0;           // 4.5 head
head_seat = 6.2;        // z of the face under the head
nut_af = 5.0;
nut_t = 2.0;
nut_ceiling = -3.5;     // z the nut pulls up against
post_r = 4.4;
bridge_layer = 0.2;     // match the slicer layer height

// --- SMA coupling nut relief, lid openings, labels ---
nut_relief_d = 11;
button_d = 2;
led_d = 3;
vent = [1.8, 12];
vent_pitch = 3.4;
label_depth = 0.6;

$fn = 64;

// --- Derived ---
inner = [board[0] + 2*board_gap, board[1] + 2*board_gap];
outer = [inner[0] + 2*wall, inner[1] + 2*wall];
inner_r = tab_r + board_gap;
outer_r = inner_r + wall;
split = sma_z;
floor_top = j6_bottom - under_gap;
z_bot = floor_top - floor_t;
ceiling = usb_z + usb_plug[1]/2 + 0.5;
z_top = ceiling + lid_t;
lap_gap = fit_clearance("loose") / 2;
nut_pocket_af = nut_af + fit_clearance("loose");
sma_slot = sma_body + 0.64;
relief_x = inner[0]/2 + lap_t + lap_gap/2;   // inside the lap gap, never on a lap face
post_step = split + seam_gap + 0.3;   // above the rim, never on its plane
screw_tip = head_seat - screw_len;

assert(wall >= 2*lap_t + lap_gap - eps, "wall too thin for the lap joint");
assert(lap_t >= min_wall, "lap below minimum wall");
assert(ceiling > usb_top, "lid hits the USB shell");
assert(screw_tip < nut_ceiling - nut_t, "screw does not pass through the nut");
assert(screw_tip > z_bot, "screw sticks out of the base");
assert(post_r - nut_pocket_af/2/cos(30) >= min_wall, "nut pocket wall too thin");
echo(outer_size=[outer[0], outer[1], z_top - z_bot], z_bot=z_bot, z_top=z_top,
     profile_measured=profile_measured);

// --- Main ---
if (part == "base") base();
else if (part == "lid") lid();
else if (part == "base_print") translate([0, 0, -z_bot]) base();
else if (part == "lid_print") translate([0, 0, z_top]) rotate([180, 0, 0]) lid();
else if (part == "exploded") { base(); translate([0, 0, 25]) lid(); }
else { base(); lid(); }

// --- Parts ---
module base() {
    difference() {
        union() {
            difference() {
                shell_solid(z_bot, split + lap_h, bed_low = true);
                translate([0, 0, floor_top]) prism(inner, inner_r, 50);
                // outer half of the wall carries on above the split
                translate([0, 0, split])
                    prism(outer - 2*[lap_t, lap_t], outer_r - lap_t, 50);
            }
            // check_scad: allow sculptor-violation -- posts belong inside the hollow; the cuts follow
            posts(floor_top - eps, 0);
        }
        openings();
        at_holes() {
            translate([0, 0, z_bot - 1]) cylinder(d = screw_d, h = 50);
            translate([0, 0, nut_ceiling]) mirror([0, 0, 1])
                hex(nut_ceiling - z_bot + eps);
            bridge_steps(nut_ceiling, 1) hex(1);
        }
    }
}

module lid() {
    difference() {
        union() {
            difference() {
                shell_solid(split + seam_gap, z_top, bed_low = false);
                translate([0, 0, ceiling - 50]) prism(inner, inner_r, 50);
                // recess that drops over the base's rim
                translate([0, 0, split - 50 + lap_h + seam_gap]) difference() {
                    prism(outer + [2, 2], outer_r + 1, 50);
                    translate([0, 0, -1])
                        prism(outer - 2*(lap_t + lap_gap)*[1, 1],
                              outer_r - lap_t - lap_gap, 52);
                }
            }
            // check_scad: allow sculptor-violation -- posts belong inside the hollow; the cuts follow
            posts(board[2], post_step + eps, inset = 2*lap_gap);
            posts(post_step, ceiling + eps);
            for (p = button_pos) translate([p[0], p[1], usb_top + 0.7])
                cylinder(d = button_d + 2*min_wall, h = ceiling - usb_top);
        }
        openings();
        at_holes() {
            translate([0, 0, -1]) cylinder(d = screw_d, h = 50);
            translate([0, 0, head_seat]) cylinder(d = head_d, h = 50);
            bridge_steps(head_seat, -1) cylinder(d = head_d, h = 1);
        }
        for (p = button_pos) translate([p[0], p[1], 0]) {
            cylinder(d = button_d, h = 50);
            translate([0, 0, z_top - 0.8]) cylinder(d1 = button_d, d2 = button_d + 1.7, h = 0.81);
        }
        translate([led_pos[0], led_pos[1], 0]) cylinder(d = led_d, h = 50);
        vents(pll_pos, 5);
        vents(esp_pos, 4);
        labels();
    }
}

// --- Cut-outs shared by both halves ---
module openings() {
    for (y = sma_y_left) sma_cut(-1, y);
    for (y = sma_y_right) sma_cut(1, y);
    window_top = usb_z + usb_plug[1]/2;
    translate([-outer[0]/2 - 1, usb_j6_y - usb_plug[0]/2, floor_top])
        cube([1 + wall + eps, usb_plug[0], window_top - floor_top]);
}

module sma_cut(side, y) {
    translate([side * (inner[0]/2 + wall/2), y, sma_z])
        cube([wall + 2, sma_slot, sma_slot], center = true);
    translate([side * relief_x, y, sma_z]) rotate([0, side * 90, 0])
        cylinder(d = nut_relief_d, h = wall + 1);
}

module vents(pos, n) {
    for (i = [0 : n - 1])
        translate([pos[0] + (i - (n - 1)/2) * vent_pitch, pos[1], ceiling - 1])
            linear_extrude(lid_t + 2) rounded_rect_2d(vent, r = vent[0]/2 - eps);
}

module labels() {
    edge = outer[0]/2 - 3;
    lid_text("RADAR SYNTH", [0, 22], 3);
    lid_text("REF IN", [-edge, 12.5], 3.6, "left");
    lid_text("RFA", [edge, 12.5], 3.6, "right");
    lid_text("RFB", [edge, -12.5], 3.6, "right");
    translate([-20.9, usb_j6_y, 0]) rotate(90) lid_text("USB", [0, 0], 2.8);
}

module lid_text(txt, pos, size, halign = "center") {
    translate([pos[0], pos[1], z_top - label_depth]) linear_extrude(1)
        text(txt, size = size, font = "Liberation Sans:style=Bold",
             halign = halign, valign = "center", spacing = 1.1);
}

// --- Building blocks ---
module prism(size, r, h) { linear_extrude(h) rounded_rect_2d(size, r = r); }

// Outer block with a chamfer on the edge that sits on the print bed.
module shell_solid(z0, z1, bed_low) {
    small = outer - 2*[chamfer, chamfer];
    hull() {
        translate([0, 0, z0 + (bed_low ? chamfer : 0)])
            prism(outer, outer_r, z1 - z0 - chamfer);
        translate([0, 0, z0]) prism(bed_low ? small : outer,
                                    bed_low ? outer_r - chamfer : outer_r, eps);
        translate([0, 0, z1 - eps]) prism(bed_low ? outer : small,
                                          bed_low ? outer_r : outer_r - chamfer, eps);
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

module hex(h) { cylinder(d = nut_pocket_af / cos(30), h = h, $fn = 6); }

// Two one-layer steps that let a hole print above a wider pocket without support.
module bridge_steps(z, dir) {
    translate([0, 0, z]) scale([1, 1, dir]) {
        translate([0, 0, -eps]) intersection() {
            children();
            translate([-10, -screw_d/2, 0]) cube([20, screw_d, bridge_layer + eps]);
        }
        translate([-screw_d/2, -screw_d/2, 0]) cube([screw_d, screw_d, 2*bridge_layer]);
    }
}
