"""Edit 07: hollow light pipes, cups open toward the LEDs.

Solid PETG pipes print cloudy; thin cups (LightPipeWall around, LightPipeTopWall on the
lid face) let much more light through. The outer shape and the lid holes are unchanged.

Globals from fcrun.py: App, doc, Params, fclib.
"""

from fclib import SketchBuilder, new_sketch, pocket, add_param

P = "Params."
add_param(Params, "LightPipeWall", "App::PropertyLength", "LightPipes", 0.4,
          "Side wall of the hollow light pipes")
add_param(Params, "LightPipeTopWall", "App::PropertyLength", "LightPipes", 0.4,
          "Top wall of the hollow light pipes, flush with the lid face")
doc.recompute()

pipes = doc.getObject("LightPipes")
sk = new_sketch(pipes, "LightPipeCavitySketch", "XY", f"{P}LightPipeBottomZ")
b = SketchBuilder(sk, Params)
inner = f"{P}LightPipeDiameter - 2 * {P}LightPipeWall"
for led in ["D90", "D402", "D302", "D202", "D102"]:
    b.circle(f"{P}{led}X", f"{P}LedRowY", inner, led)
b.circle(f"{P}D93X", f"{P}D93Y", inner, "D93")
# XY sketch: a reversed pocket cuts upward, from the pipe bottom to under the top wall.
pocket(pipes, "LightPipeCavities", sk, f"{P}TopZ - {P}LightPipeTopWall - {P}LightPipeBottomZ",
       reversed_=True)
