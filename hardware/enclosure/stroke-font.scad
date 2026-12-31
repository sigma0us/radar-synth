// Single-stroke capitals for engraved labels on 3D-printed parts.
// Every groove is `stroke` wide and the inside of every letter stays wide enough
// to print, which no installed font guarantees at this size. Only the letters
// this enclosure uses are drawn; anything else stops the build.
// A, B and R have stencil gaps, so the insides of the letters stay joined to the
// face around them. Otherwise they print as loose specks on the bed.

function glyph(c) =   // polylines on a 1 x 1 cell
    c == "A" ? [[[0,0],[0,.75],[.25,1],[.75,1],[1,.75],[1,0]], [[0,.36],[1,.36]]] :
    c == "B" ? [[[0,0],[0,1],[.8,1],[1,.88],[1,.62],[.8,.5],[1,.38],[1,.12],[.8,0],[0,0]], [[0,.5],[.8,.5]]] :
    c == "E" ? [[[1,0],[0,0],[0,1],[1,1]], [[0,.5],[.8,.5]]] :
    c == "F" ? [[[0,0],[0,1],[1,1]], [[0,.5],[.8,.5]]] :
    c == "H" ? [[[0,0],[0,1]], [[1,0],[1,1]], [[0,.5],[1,.5]]] :
    c == "I" ? [[[.5,0],[.5,1]]] :
    c == "N" ? [[[0,0],[0,1],[1,0],[1,1]]] :
    c == "R" ? [[[0,0],[0,1],[.75,1],[1,.85],[1,.6],[.75,.45],[0,.45]], [[.55,.45],[1,0]]] :
    c == "S" ? [[[1,.85],[.75,1],[.25,1],[0,.85],[0,.65],[.25,.52],[.75,.48],[1,.35],[1,.15],[.75,0],[.25,0],[0,.15]]] :
    c == "T" ? [[[0,1],[1,1]], [[.5,1],[.5,0]]] :
    c == "Y" ? [[[0,1],[.5,.5],[1,1]], [[.5,.5],[.5,0]]] :
    c == " " ? [] :
    assert(false, str("stroke-font: no glyph for ", c)) [];

// Heights of the bars that stop short of the stem, one per closed counter.
function gap_bars(c) = c == "A" ? [.36] : c == "B" ? [0, .5] : c == "R" ? [.45] : [];

// Start of letter i. A space is half a letter wide.
function letter_x(txt, i, pitch) =
    i == 0 ? 0 : letter_x(txt, i - 1, pitch) + (txt[i - 1] == " " ? pitch/2 : pitch);

// size is the full letter height; cell is the width between stroke centers and
// gap the solid material left between letters. tie is the width of the stencil gaps.
// Vertically centered.
module stroke_text(txt, size, cell, stroke = 0.65, gap = 0.85, tie = 0.7, halign = "left") {
    pitch = cell + stroke + gap;
    total = letter_x(txt, len(txt), pitch) - gap;
    x0 = halign == "left" ? 0 : halign == "right" ? -total : -total/2;
    for (i = [0 : len(txt) - 1])
        translate([x0 + stroke/2 + letter_x(txt, i, pitch), -(size - stroke)/2])
            difference() {
                for (line = glyph(txt[i]), k = [0 : len(line) - 2])
                    hull() for (p = [line[k], line[k + 1]])
                        translate([p[0] * cell, p[1] * (size - stroke)])
                            circle(d = stroke, $fn = 32);
                if (tie > 0) for (y = gap_bars(txt[i]))
                    translate([stroke/2, y * (size - stroke) - stroke/2 - 0.1])
                        square([tie, stroke + 0.2]);
            }
}
