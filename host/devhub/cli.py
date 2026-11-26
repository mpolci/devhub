"""Command line interface: `devhub ...` or `python -m devhub ...`."""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import List, Optional

from . import protocol as p
from .device import Devhub, DevhubError, list_devices
from .protocol import RelayState
from .usbtree import attached_devices

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_FAULT = 2  # the command worked but a port is latched in fault

# Help texts. Each command has a usage line, a one-line summary for the short guide
# (`devhub` with no arguments) and a detailed description for `devhub help [command]`.
_COMMANDS = [
    ("list", "list", "list connected devhubs", """
Print the serial number of every devhub connected to this computer, one per line.
Exit code 1 when none is found.
"""),
    ("info", "info", "firmware version and build time", """
Print protocol and firmware versions, number of ports and relays, optional
capabilities of the firmware, serial number and when the firmware was built
(UTC): with the version unchanged during development, the build time tells
which firmware is on the board.
"""),
    ("status", "status [--json]", "ports (state, current, charge) and relay", f"""
Print the system flags, the state of each port and of the relay. On macOS and
Linux each port also shows the device attached to it, as the computer sees it:
manufacturer and product, [VID:PID] and its serial ports (e.g. /dev/cu.usbmodem1103);
'-' when nothing is attached to a port that is on.

Port states: off, on, cycling (power cycle in progress), FAULT (latched off).
Each port shows its current (13.3 mA steps, about 2 % above 200 mA) and the
charge it delivered since the count was last reset, in mAh (4.5 %, updated
once a second); '?' if the port controller cannot be read.
  fault causes  overcurrent, overtemperature, current_limit (over the port limit
                longer than its tolerance, see 'limit'), budget (switched off to
                keep the total within the power supply), generic: the port is switched off
                and stays off until 'port <n> on' or 'port <n> clear', or until
                its button is pressed.
  warnings      discharge_failed, back_voltage (the board on the port has its own
                supply), vbus_low: reported only, the port keeps working;
                budget: its limit was lowered because the total current went
                above the power supply (see 'limit').
System flags: hub_configured (normal), input_fault (power input protection
tripped), controller_12_error / controller_34_error (port controller of ports
1-2 or 3-4 not responding).
Temperature: of the controller chip (MCU) at the centre of the board, a few
degrees accurate. It follows the board, not the hottest parts: the port
controllers switch a port off on their own above 120 °C (overtemperature).

  --json   print the status as JSON, for scripts.

Exit code {EXIT_FAULT} when a port is latched in fault.
"""),
    ("port", "port <n> on|off|cycle|clear|reset-charge [--ms MS] [--wait]", "switch, power cycle, clear a fault, reset the charge count", f"""
Control port n (1-4, as on the front panel). VBUS and data lines are switched
together. Instead of the number, the port can be given by its label (see
'label') or by @text: the port whose attached device matches the text, as in
'find', which must match exactly one port.

  on       power the port and connect its data lines. On a port latched in
           fault this is the explicit retry: the fault is cleared first.
  off      switch the port off.
  cycle    switch the port off for --ms milliseconds, then on again
           ({p.CYCLE_MIN_MS}-{p.CYCLE_MAX_MS}, default {p.CYCLE_DEFAULT_MS}). The off time starts at
           switch-off and includes the VBUS discharge. The cycle runs in the
           devhub: the command returns at once.
  clear    remove the fault latch; the port stays off.
  reset-charge
           restart the charge count of the port from zero (see 'status';
           'defaults charge-reset' does it at every turn-on).

on and off during a cycle cancel it. A cycle only removes the power that the
port supplies: a board with its own power supply keeps running, use the relay
or a reset line for it.

With --wait (macOS and Linux), 'on' and 'cycle' return only when a device is
attached to the port and enumerated by the computer, and print it with its
serial ports; exit code 1 if none appears within --timeout seconds (default 10).
After a cycle it waits for the new enumeration, not for the old one.

  devhub port 2 cycle            port 2 off for 1 s, then on
  devhub port 2 cycle --ms 3000  port 2 off for 3 s
  devhub port 2 cycle --wait     ... and wait for the board to come back
  devhub port @esp32 cycle       power cycle the port where the ESP32 is
"""),
    ("limit", "limit [<port> <current> [--tolerance MS]|supply <current>]", "current limits of the ports", f"""
Without arguments print the current limit of every port, the current the power
supply can deliver and the worst case: the input current if every port draws
its limit, plus up to {p.INTERNAL_MAX_MA / 1000:.2f} A used by the devhub itself. Above the supply,
an overload can switch the whole devhub off.

Limits up to {p.CC_MAX_MA / 1000:.2f} A: above the limit the port controller holds the current
and lets the voltage drop. Short peaks, like the capacitors of a device
charging at turn-on or when it is plugged in, go through; if the port stays
limited longer than its tolerance (default 100 ms) it is switched off and
latched with cause current_limit. It never goes above a ceiling, the next step
up (0.53 -> 0.96, 0.96 and 1.07 -> 1.28, 1.28 -> 1.60 A), where the controller
switches it off at once. Higher limits: the port is switched off about 6 ms
after going above, cause overcurrent. Choose a limit with margin over the
normal consumption, as for a fuse.

  <port> <current>    set the limit of a port, applied at once. Steps (A): 0.53 0.96 1.07 1.28 1.60 2.13 2.67
                      (2.67 A is the maximum, set by the board); the largest
                      step not above the value is used.
  --tolerance MS      time in current limiting before the port is switched off
                      ({p.TOLERANCE_MIN_MS}-{p.TOLERANCE_MAX_MS} ms); kept if not given.
  supply <current>    current the power supply can deliver (factory 3 A).
                      When the ports plus the devhub itself stay above it
                      for 50 ms, the devhub lowers the limit of the port
                      drawing most, to the step that brings the total back
                      (warning budget; its LED goes off briefly every second);
                      a port already at 0.53 A is switched
                      off and latched (cause budget). A lowered limit stays
                      until the port is switched on again or its limit is
                      set; meanwhile the port may stay in current limiting,
                      as a charging device does.

Current as amperes (1.07, 1.07A), milliamperes (530mA) or 'max'. The settings
are kept in flash with 'defaults save'.

  devhub limit 2 0.53            port 2 at most 0.53 A
  devhub limit 2 0.53 --tolerance 500
  devhub limit supply 5          a 5 A power supply
"""),
    ("label", "label [<port>|relay <text>|--clear]", "names of the ports and of the relay", f"""
Without arguments print the label of every port and of the relay; with a port
(or 'relay') and a text set its label, with --clear remove it. A label has up
to {p.LABEL_MAX_BYTES} bytes, no spaces, does not start with @, and is neither a number
nor 'relay'. It is shown by 'status' and can be used in place of the port or
relay number. Labels are kept in flash with 'defaults save'.

  devhub label 2 nucleo-f4 && devhub defaults save
  devhub port nucleo-f4 cycle
  devhub label relay dut-power
  devhub relay dut-power cycle
"""),
    ("find", "find <text>", "ports whose device matches the text", """
Print the ports whose attached device matches the text (macOS and Linux):
case-insensitive, on manufacturer, product, serial number, VID:PID or serial
port name. Exit code 1 when no device matches.

  devhub find esp32          port 1: Espressif ... /dev/cu.usbmodem212101
  devhub find 0483:          every ST device
"""),
    ("all", "all on|off", "switch every port", """
  on    switch on every port, 100 ms apart to limit the inrush current. Ports
        latched in fault stay off.
  off   switch off every port and cancel the cycles in progress.
"""),
    ("relay", "relay <n>|<label> connect|disconnect|cycle [--ms MS]", "auxiliary relay line", f"""
Control the auxiliary line on the two banana jacks (COM and NC). There is one
relay: n is always 1, or its label (see 'label'). At power-on the relay is at
rest: line connected.

  connect      close the line (relay at rest).
  disconnect   open the line; the relay LED is on while the line is open.
  cycle        open the line for --ms milliseconds, then close it again
               ({p.RELAY_PULSE_MIN_MS}-{p.RELAY_PULSE_MAX_MS}, default 500). It runs in the devhub: the
               command returns at once.

  devhub relay 1 cycle --ms 2000   cut the line for 2 s
"""),
    ("defaults", "defaults show|set|charge-reset [ports...]|save", "settings kept in flash", """
Settings kept by the devhub: the ports switched on when it powers up (factory
setting: all), the ports whose charge count restarts from zero at every
turn-on (factory setting: none), the port and relay labels (see 'label') and the
current limits (see 'limit').

  show                        print both settings.
  set [ports...]              ports enabled at power-on; none = all off.
  charge-reset [ports...]     ports whose charge count is reset when they switch
                              on (command, button, end of a cycle, power-on);
                              none = only 'port <n> reset-charge' resets it.
  save                        write the settings, labels included, to flash.
                              Without save the changes are lost at the next
                              power-on.

  devhub defaults set 1 3 && devhub defaults save
  devhub defaults charge-reset 2      count port 2 from each turn-on
"""),
    ("log", "log [--interval MS] [--duration S]", "record port currents as CSV", """
Read the status every --interval milliseconds (default 1000, minimum 50) and
print one CSV line per reading, until Ctrl-C or for --duration seconds:

  time_s,temp_c,p1_on,p1_ma,p1_mah,p2_on,p2_ma,p2_mah,...

time_s is counted from the start; pN_on is 1 when the port is on; a field is
empty when the value cannot be read. The port controllers update the current
every 2 ms and the charge once a second.

  devhub log --interval 100 --duration 60 > run.csv
"""),
    ("watch", "watch [--json]", "print events as they happen", """
Print events until Ctrl-C: port_changed, port_fault, port_warning,
relay_changed, power_changed. Each event says what caused it (origin):
command, button, timer (end of a cycle), fault or startup.

  --json   one JSON object per line, for scripts.
"""),
    ("hub", "hub reset", "reset the USB hub", """
Reset the USB hub chip. Every device on the ports, and the devhub control
interface itself, disconnects from the computer and enumerates again.
Use it when the hub stops talking to the computer.
"""),
    ("reboot", "reboot", "restart the controller firmware", """
Restart the firmware of the devhub controller. The USB hub is not reset; the
ports switch off and come back according to the power-on defaults.
"""),
    ("bootloader", "bootloader", "enter firmware update mode (DFU)", """
Restart the controller in the ST bootloader, ready for a firmware update over
USB through the hub. Then, with dfu-util installed:

  dfu-util -a 0 -s 0x08000000:leave -D devhub.bin

The devhub restarts with the new firmware at the end of the update.
"""),
    ("help", "help [command]", "detailed guide, or details of one command", """
Without arguments print the whole guide; with a command name print only the
details of that command.
"""),
]

_HEADER = "devhub - control a devhub USB hub: four switchable USB ports and an auxiliary relay line"
_USAGE = "devhub [-s SERIAL] <command> [arguments]"


def _short_guide() -> str:
    lines = [_HEADER, "", f"Usage: {_USAGE}", "", "Commands:"]
    for _, usage, summary, _ in _COMMANDS:
        if len(usage) <= 32:
            lines.append(f"  {usage:<32}  {summary}")
        else:
            lines += [f"  {usage}", f"  {'':<32}  {summary}"]
    lines += [
        "",
        "Examples:",
        "  devhub status                     state of every port",
        "  devhub port 2 cycle               power cycle port 2 (1 s off)",
        "  devhub relay 1 cycle --ms 2000    cut the relay line for 2 s",
        "",
        "Run 'devhub help' for the full guide, 'devhub help <command>' for one command.",
    ]
    return "\n".join(lines)


def _command_help(name: str) -> str:
    for cmd, usage, summary, details in _COMMANDS:
        if cmd == name:
            return f"devhub {usage}\n    {summary}\n{details}"
    raise KeyError(name)


def _full_guide() -> str:
    parts = [
        _HEADER,
        "",
        f"Usage: {_USAGE}",
        "",
        "Options:",
        "  -s, --serial SERIAL   choose the devhub when more than one is connected",
        "                        (serial numbers from 'devhub list').",
        "  -h, --help            short guide.",
        "",
        "Ports and relays are numbered from 1. Ports, cycles and relay pulses are",
        "handled by the devhub itself: they keep working when the computer is",
        "disconnected, and the front panel buttons always work.",
        "",
        "Exit codes: 0 success, 1 error (device not found, command refused, ...),",
        f"{EXIT_FAULT} from 'status' when a port is latched in fault.",
        "",
        "On macOS only one program at a time can open the devhub: while 'devhub watch'",
        "runs, other devhub commands cannot reach it.",
        "",
        "COMMANDS",
    ]
    for cmd, *_ in _COMMANDS:
        parts += ["", _command_help(cmd).rstrip("\n")]
    return "\n".join(parts)


class _ShortHelpAction(argparse.Action):
    def __init__(self, option_strings, dest, **kwargs):
        super().__init__(option_strings, dest, nargs=0, default=argparse.SUPPRESS, help="short guide")

    def __call__(self, parser, namespace, values, option_string=None):
        print(_short_guide())
        parser.exit()


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="devhub", usage=_USAGE, add_help=False)
    ap.add_argument("-h", "--help", action=_ShortHelpAction)
    ap.add_argument("-s", "--serial", help="serial number, when several devhubs are connected")
    sub = ap.add_subparsers(dest="command", required=True)
    summaries = {cmd: summary for cmd, _, summary, _ in _COMMANDS}

    def add(name: str) -> argparse.ArgumentParser:
        return sub.add_parser(name, help=summaries[name], description=summaries[name])

    add("list")
    add("info")

    st = add("status")
    st.add_argument("--json", action="store_true", help="print the status as JSON")

    port = add("port")
    port.add_argument("n", metavar="port", help="port number 1-4, label, or @text to choose it by attached device")
    port.add_argument("action", choices=["on", "off", "cycle", "clear", "reset-charge"])
    port.add_argument("--ms", type=int, default=p.CYCLE_DEFAULT_MS, help="off time of a cycle (default %(default)s)")
    port.add_argument("--wait", action="store_true", help="on, cycle: wait for the device to enumerate")
    port.add_argument("--timeout", type=float, default=10.0, help="for --wait, seconds (default %(default)s)")

    limit = add("limit")
    limit.add_argument("target", nargs="?", metavar="port|supply", help="port number, label, @text, or 'supply'")
    limit.add_argument("current", nargs="?", help="amperes, NmA or 'max'")
    limit.add_argument("--tolerance", type=int, help="ms in current limiting before switching off")

    label = add("label")
    label.add_argument("port", nargs="?", help="port number, label, @text, or 'relay'")
    label.add_argument("text", nargs="?", help="new label")
    label.add_argument("--clear", action="store_true", help="remove the label")

    find = add("find")
    find.add_argument("text")

    all_ = add("all")
    all_.add_argument("action", choices=["on", "off"])

    relay = add("relay")
    relay.add_argument("n", metavar="relay", help="relay number, always 1, or its label")
    relay.add_argument("action", choices=["connect", "disconnect", "cycle"])
    relay.add_argument("--ms", type=int, default=500, help="disconnect time of a cycle (default %(default)s)")

    df = add("defaults")
    df.add_argument("action", choices=["show", "set", "charge-reset", "save"])
    df.add_argument("ports", nargs="*", type=int, help="for 'set' and 'charge-reset' (none = no port)")

    hub = add("hub")
    hub.add_argument("action", choices=["reset"])

    log = add("log")
    log.add_argument("--interval", type=int, default=1000, help="milliseconds between readings (default %(default)s)")
    log.add_argument("--duration", type=float, help="seconds; default until Ctrl-C")

    watch = add("watch")
    watch.add_argument("--json", action="store_true", help="one JSON object per line")

    add("reboot")
    add("bootloader")

    hp = add("help")
    hp.add_argument("topic", nargs="?", metavar="command", help="command to describe")
    return ap


def _print_status(dev: Devhub, as_json: bool) -> int:
    status = dev.status()
    labels = dev.get_labels()
    relay_labels = dev.get_relay_labels()
    devices = attached_devices(dev.info().serial)  # None: not available on this platform
    if as_json:
        d = status.to_dict()
        limits = dev.get_limits()
        for port in d["ports"]:
            port["label"] = labels[port["port"] - 1] or None
            port["limit_ma"] = limits.ports_ma[port["port"] - 1]
        for relay in d["relays"]:
            relay["label"] = relay_labels[relay["relay"] - 1] or None
        d["supply_ma"] = limits.supply_ma
        if devices is not None:
            for port in d["ports"]:
                found = devices.get(port["port"])
                port["device"] = found.to_dict() if found else None
        print(json.dumps(d, indent=2))
    else:
        system = status.to_dict()["system"]
        print("system:", ", ".join(system) if system else "-")
        if status.mcu_temp_c is not None:
            print(f"temperature: {status.mcu_temp_c} °C (controller chip)")
        width = max(map(len, labels))
        for port in status.ports:
            d = port.to_dict()
            name = f"port {port.port}" + (f" {labels[port.port - 1]:<{width}}" if width else "")
            state = "FAULT" if d["fault"] else "cycling" if d["cycle_active"] else "on" if d["enabled"] else "off"
            current = "?" if port.current_ma is None else f"{port.current_ma} mA"
            charge = "?" if port.charge_uah is None else f"{port.charge_uah / 1000:.2f} mAh"
            line = f"{name}: {state:<7} {current:>8} {charge:>12}"
            found = devices.get(port.port) if devices is not None else None
            if found:
                line += "  " + found.describe()
            elif devices is not None and port.enabled:
                line += "  -"
            extra = []
            if d["fault_causes"]:
                extra.append("cause: " + ", ".join(d["fault_causes"]))
            if d["warnings"]:
                extra.append("warnings: " + ", ".join(d["warnings"]))
            if extra:
                line += f"  ({'; '.join(extra)})"
            print(line.rstrip())
        for i, relay in enumerate(status.relays):
            line = "disconnected" if relay & RelayState.DISCONNECTED else "connected"
            pulse = " (pulse in progress)" if relay & RelayState.PULSE_ACTIVE else ""
            name = f"relay {i + 1}" + (f" {relay_labels[i]}" if relay_labels[i] else "")
            print(f"{name}: {line}{pulse}")
    return EXIT_FAULT if any(port.faulted for port in status.ports) else EXIT_OK


class _UsageError(Exception):
    """A command line argument that cannot be applied."""


def _find(serial: str, text: str) -> dict:
    devices = attached_devices(serial)
    if devices is None:
        raise _UsageError("the USB device list is available only on macOS and Linux")
    return {port: d for port, d in sorted(devices.items()) if d.matches(text)}


def _check_label(text: str) -> None:
    if not text or len(text.encode("utf-8")) > p.LABEL_MAX_BYTES:
        raise _UsageError(f"a label has 1 to {p.LABEL_MAX_BYTES} bytes")
    if (text.startswith("@") or text.isdigit() or text.lower() == "relay"
            or any(c.isspace() or not c.isprintable() for c in text)):
        raise _UsageError("a label has no spaces, does not start with @, is not a number nor 'relay'")


def _resolve_port(dev: Devhub, spec: str) -> int:
    """Port number from a command line argument: a number, a label, or @text for the attached device."""
    if spec.startswith("@"):
        found = _find(dev.info().serial, spec[1:])
        if len(found) != 1:
            what = "no device matches" if not found else "several ports match: " + ", ".join(map(str, found))
            raise _UsageError(f"'{spec}': {what}")
        return next(iter(found))
    if spec.isdigit():
        return int(spec)
    for port, label in enumerate(dev.get_labels(), start=1):
        if label and label.lower() == spec.lower():
            return port
    raise _UsageError(f"invalid port '{spec}': not a number nor a label; @text chooses by attached device")


def _resolve_relay(dev: Devhub, spec: str) -> int:
    """Relay number from a command line argument: a number or a label."""
    if spec.isdigit():
        return int(spec)
    for relay, label in enumerate(dev.get_relay_labels(), start=1):
        if label and label.lower() == spec.lower():
            return relay
    raise _UsageError(f"invalid relay '{spec}': not a number nor a label")


def _parse_current(text: str) -> int:
    """Current from the command line, in mA: amperes, NmA, NA or 'max'."""
    t = text.strip().lower()
    if t == "max":
        return p.PORT_LIMIT_STEPS_MA[-1]
    try:
        if t.endswith("ma"):
            return int(round(float(t[:-2])))
        return int(round(float(t[:-1] if t.endswith("a") else t) * 1000))
    except ValueError:
        raise _UsageError(f"invalid current '{text}': amperes (1.07), milliamperes (530mA) or 'max'") from None


def _print_limits(limits: p.Limits) -> None:
    for port, ma in enumerate(limits.ports_ma, start=1):
        if ma <= p.CC_MAX_MA:
            how = (f"up to {limits.ceiling_ma(ma) / 1000:.2f} A for at most "
                   f"{limits.tolerances_ms[port - 1]} ms")
        else:
            how = "switched off about 6 ms above it"
        now = limits.in_force_ma[port - 1]
        if now < ma:
            how = f"lowered to {now / 1000:.2f} A by the supply budget"
        print(f"port {port}: {ma / 1000:.2f} A, {how}")
    print(f"supply: {limits.supply_ma / 1000:.2f} A")
    worst = limits.worst_case_ma
    margin = limits.supply_ma - worst
    verdict = f"{margin / 1000:.2f} A margin" if margin >= 0 else f"{-margin / 1000:.2f} A above the supply"
    print(f"worst case: {sum(limits.ports_ma) / 1000:.2f} A from the ports + {p.INTERNAL_MAX_MA / 1000:.2f} A inside"
          f" = {worst / 1000:.2f} A, {verdict}")


def _wait_for_device(dev: Devhub, serial: str, port: int, before, timeout: float) -> int:
    """Wait until the port is on and a device other than `before` is enumerated on it.

    `before` is the device seen before the command, to be ignored (None to accept any).
    """
    deadline = time.monotonic() + timeout
    seen = None
    while True:
        state = dev.status().ports[port - 1]
        if state.faulted:
            print(f"devhub: port {port} latched in fault", file=sys.stderr)
            return EXIT_ERROR
        if state.enabled and not state.cycle_active:
            found = (attached_devices(serial) or {}).get(port)
            if found and (before is None or found.session != before.session):
                # The serial ports appear shortly after the device: wait for two equal reads.
                if found == seen:
                    print(f"port {port}: {found.describe()}")
                    return EXIT_OK
                seen = found
        if time.monotonic() > deadline:
            print(f"devhub: no device enumerated on port {port} within {timeout:g} s", file=sys.stderr)
            return EXIT_ERROR
        time.sleep(0.2)


def _port_command(dev: Devhub, args: argparse.Namespace) -> int:
    args.n = _resolve_port(dev, args.n)
    before = None
    if args.wait:
        if args.action not in ("on", "cycle"):
            print("devhub: --wait applies to 'on' and 'cycle'", file=sys.stderr)
            return EXIT_ERROR
        serial = dev.info().serial
        devices = attached_devices(serial)
        if devices is None:
            print("devhub: --wait needs the USB device list, available on macOS and Linux", file=sys.stderr)
            return EXIT_ERROR
        # 'on' on a port already on accepts the device already there.
        if args.action == "cycle" or not dev.status().ports[args.n - 1].enabled:
            before = devices.get(args.n)
    if args.action == "on":
        dev.set_port(args.n, True)
    elif args.action == "off":
        dev.set_port(args.n, False)
    elif args.action == "cycle":
        dev.cycle_port(args.n, args.ms)
    elif args.action == "clear":
        dev.clear_fault(args.n)
    else:
        dev.reset_charge(args.n)
    if args.wait:
        return _wait_for_device(dev, serial, args.n, before, args.timeout)
    return EXIT_OK


LOG_MIN_INTERVAL_MS = 50


def _log(dev: Devhub, interval_ms: int, duration: Optional[float]) -> int:
    if interval_ms < LOG_MIN_INTERVAL_MS:
        raise _UsageError(f"--interval must be at least {LOG_MIN_INTERVAL_MS} ms")
    n_ports = dev.info().n_ports
    header = ["time_s", "temp_c"] + [f"p{i}_{k}" for i in range(1, n_ports + 1) for k in ("on", "ma", "mah")]
    print(",".join(header), flush=True)

    def field(value) -> str:
        return "" if value is None else str(value)

    start = time.monotonic()
    k = 0
    try:
        while True:
            status = dev.status()
            row = [f"{time.monotonic() - start:.3f}", field(status.mcu_temp_c)]
            for port in status.ports:
                mah = None if port.charge_uah is None else f"{port.charge_uah / 1000:.3f}"
                row += ["1" if port.enabled else "0", field(port.current_ma), field(mah)]
            print(",".join(row), flush=True)
            if duration is not None and time.monotonic() - start >= duration:
                break
            # Fixed rate: the next reading is due k intervals after the start.
            k += 1
            time.sleep(max(0.0, start + k * interval_ms / 1000 - time.monotonic()))
    except KeyboardInterrupt:
        pass
    return EXIT_OK


def _run(args: argparse.Namespace) -> int:
    if args.command == "help":
        if args.topic is None:
            print(_full_guide())
            return EXIT_OK
        try:
            print(_command_help(args.topic).rstrip("\n"))
        except KeyError:
            print(f"devhub: unknown command '{args.topic}'; run 'devhub help' for the list", file=sys.stderr)
            return EXIT_ERROR
        return EXIT_OK

    if args.command == "list":
        devices = list_devices()
        serials = sorted({d.get("serial_number") or "?" for d in devices})
        for serial in serials:
            print(serial)
        return EXIT_OK if serials else EXIT_ERROR

    with Devhub(args.serial) as dev:
        if args.command == "info":
            info = dev.info().to_dict()
            for key, value in info.items():
                print(f"{key}: {', '.join(value) if isinstance(value, list) else value}")
        elif args.command == "status":
            return _print_status(dev, args.json)
        elif args.command == "port":
            return _port_command(dev, args)
        elif args.command == "limit":
            if args.target is not None:
                if args.current is None:
                    raise _UsageError("give the current: devhub limit <port>|supply <current>")
                ma = _parse_current(args.current)
                if args.target == "supply":
                    if not p.SUPPLY_LIMIT_MIN_MA <= ma <= p.SUPPLY_LIMIT_MAX_MA:
                        raise _UsageError(f"supply from {p.SUPPLY_LIMIT_MIN_MA / 1000:g} to "
                                          f"{p.SUPPLY_LIMIT_MAX_MA / 1000:g} A")
                    dev.set_supply_limit(ma)
                else:
                    if ma < p.PORT_LIMIT_STEPS_MA[0]:
                        raise _UsageError(f"the lowest port limit is {p.PORT_LIMIT_STEPS_MA[0] / 1000:.2f} A")
                    if args.tolerance is not None and not p.TOLERANCE_MIN_MS <= args.tolerance <= p.TOLERANCE_MAX_MS:
                        raise _UsageError(f"tolerance from {p.TOLERANCE_MIN_MS} to {p.TOLERANCE_MAX_MS} ms")
                    dev.set_port_limit(_resolve_port(dev, args.target), min(ma, 0xFFFF), args.tolerance)
            _print_limits(dev.get_limits())
            if args.target is not None:
                print("(kept in flash only after 'devhub defaults save')")
        elif args.command == "label":
            if args.port is not None:
                if args.text is None and not args.clear:
                    raise _UsageError("give the new label, or --clear to remove it")
                if args.text is not None:
                    _check_label(args.text)
                text = "" if args.clear else args.text
                if args.port.lower() == "relay":
                    dev.set_relay_label(1, text)
                else:
                    dev.set_label(_resolve_port(dev, args.port), text)
            for port, label in enumerate(dev.get_labels(), start=1):
                print(f"port {port}: {label or '-'}")
            for relay, label in enumerate(dev.get_relay_labels(), start=1):
                print(f"relay {relay}: {label or '-'}")
            if args.port is not None:
                print("(kept in flash only after 'devhub defaults save')")
        elif args.command == "find":
            found = _find(dev.info().serial, args.text)
            for port, device in found.items():
                print(f"port {port}: {device.describe()}")
            return EXIT_OK if found else EXIT_ERROR
        elif args.command == "all":
            dev.set_all(args.action == "on")
        elif args.command == "relay":
            relay = _resolve_relay(dev, args.n)
            if args.action == "cycle":
                dev.pulse_relay(relay, args.ms)
            else:
                dev.set_relay(relay, disconnected=args.action == "disconnect")
        elif args.command == "defaults":
            if args.action == "set":
                dev.set_defaults(args.ports)
            elif args.action == "charge-reset":
                dev.set_charge_reset(args.ports)
            elif args.action == "save":
                dev.save_defaults()
            print("ports enabled at power-on:", " ".join(map(str, dev.get_defaults())) or "none")
            print("charge reset at turn-on:  ", " ".join(map(str, dev.get_charge_reset())) or "none")
            _print_limits(dev.get_limits())
        elif args.command == "hub":
            dev.reset_hub()
        elif args.command == "log":
            return _log(dev, args.interval, args.duration)
        elif args.command == "watch":
            try:
                for event in dev.events():
                    d = event.to_dict()
                    if args.json:
                        print(json.dumps(d), flush=True)
                    else:
                        name = d.pop("event")
                        print(name, " ".join(f"{k}={','.join(v) if isinstance(v, list) else v}" for k, v in d.items()),
                              flush=True)
            except KeyboardInterrupt:
                pass
        elif args.command == "reboot":
            dev.reboot()
        elif args.command == "bootloader":
            dev.enter_bootloader()
    return EXIT_OK


def main(argv: Optional[List[str]] = None) -> int:
    if not (sys.argv[1:] if argv is None else argv):
        print(_short_guide())
        return EXIT_OK
    args = _parser().parse_args(argv)
    try:
        return _run(args)
    except (DevhubError, _UsageError) as exc:
        print(f"devhub: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
