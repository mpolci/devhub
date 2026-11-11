"""Edit 08: light pipes and shrouds come down around the LEDs.

The pipe bottom (and the opaque shroud with it) moves from just above the LED to just
above the PCB top face, so each hollow pipe encloses its LED. The LED (2.0 x 1.25 mm) and
its pads (up to 1.59 mm from the LED centre) stay inside the cavity
(LightPipeDiameter - 2 * LightPipeWall).

Globals from fcrun.py: App, doc, Params, fclib.
"""

Params.setExpression("LightPipeBottomZ", "Params.LightPipeGap")
Params.setDocumentationOfProperty("LightPipeBottomZ", "Light pipe and shroud bottom")
Params.setDocumentationOfProperty("LightPipeGap", "Gap between light pipe / shroud bottom and the PCB top face")
