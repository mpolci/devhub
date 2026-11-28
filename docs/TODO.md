# TODO

## Future hardware revisions

- [ ] **Replace relay driver U9.** Drive the K1 coil with an AO3400A logic-level N-channel MOSFET, a 1N4148W flyback diode across the coil, and a 100 kΩ pull-down resistor from gate to ground. Verify that the relay actuates at 4.5 V and 40 °C and that the coil stays de-energized during reset and in DFU mode.
- [ ] **Invert the behavior of relay status LED D90.** Turn the LED on when the circuit between the binding posts is closed and off when it is open. With the jumper in its default COM–NC position, the LED should be on when the relay is de-energized and off during any disconnection, including timed ones.
