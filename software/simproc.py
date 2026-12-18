"""
TinyTapeout MicroPython REPL test script for tt_um_ieeeuoftasic_simproc (ttsky25b).

Pinout (from https://www.tinytapeout.com/chips/ttsky25b/tt_um_ieeeuoftasic_simproc):
  - ui_in[0]  : uart_rx  (host -> ASIC, idle HIGH)
  - ui_in[7:1]: unused
  - uo_out[0] : uart_tx  (ASIC -> host)
  - uo_out[1] : halt flag
  - uo_out[2] : done flag
  - uo_out[7:3]: unused
  - uio[7:0]  : clk_per_bit[7:0] (clocks per UART bit, driven by RP -> uio_oe_pico = 0xFF)

Usage on TinyTapeout Demo Board REPL (via mpremote or serial terminal):
  1. Copy this file to the board:
       mpremote fs cp software/simproc.py :/simproc.py
  2. In the REPL:
       import simproc as sp
       sp.setup()
       sp.run_bringup_tests()
"""

import time
from ttboard.demoboard import DemoBoard
from ttboard.mode import RPMode

# SimProc UART 3-byte command opcodes: [CMD, ADDR, DATA]
CMD_READ   = 0xA3
CMD_WRITE  = 0x5C
CMD_PING   = 0xF0
CMD_RUN    = 0x3F
CMD_HALT   = 0xC7
CMD_STEP   = 0x6D
CMD_SET_PC = 0x99
CMD_GET_PC = 0xB2

# Default timing for board-agnostic MicroPython bit-banged UART:
#   f_clk = 100_000 Hz, clk_per_bit = 200 -> 500 baud (2000 us per bit)
DEFAULT_CLK_HZ = 100_000
DEFAULT_CLK_PER_BIT = 200

tt = DemoBoard.get()
_bit_us = int(1_000_000 * DEFAULT_CLK_PER_BIT // DEFAULT_CLK_HZ)
_rx_pin = None
_tx_pin = None


def setup(clk_hz=DEFAULT_CLK_HZ, clk_per_bit=DEFAULT_CLK_PER_BIT):
    """Enable tt_um_ieeeuoftasic_simproc, configure pins/clock, and reset.

    Note: tt_um_ieeeuoftasic_simproc maps uio[7:0] to clk_per_bit[9:2] (i.e. uio_in * 4).
    """
    global _bit_us, _rx_pin, _tx_pin
    uio_val = clk_per_bit // 4
    if not (1 <= uio_val <= 255):
        raise ValueError("clk_per_bit // 4 must fit in uio[7:0] (4..1020)")

    effective_cpb = uio_val * 4
    _bit_us = int(1_000_000 * effective_cpb // clk_hz)

    # 1. Take RP control and enable the SimProc project
    tt.mode = RPMode.ASIC_RP_CONTROL
    tt.shuttle.tt_um_ieeeuoftasic_simproc.enable()

    # 2. Drive all uio[7:0] from RP for clk_per_bit[9:2]
    tt.uio_oe_pico.value = 0xFF
    tt.uio_in.value = uio_val

    # 3. Keep uart_rx (ui_in[0]) idle HIGH before releasing reset
    tt.ui_in.value = 0x01
    _rx_pin = tt.pins.ui_in0.raw_pin
    _tx_pin = tt.pins.uo_out0.raw_pin
    _rx_pin.value(1)

    # 4. Start project clock and pulse reset
    tt.clock_project_PWM(clk_hz)
    tt.reset_project(True)
    time.sleep_ms(10)
    tt.reset_project(False)
    time.sleep_ms(5)

    print(
        "SimProc ready: clk={} Hz, uio_in={}, clk_per_bit={}, baud={} ({} us/bit)".format(
            clk_hz, uio_val, effective_cpb, clk_hz // effective_cpb, _bit_us
        )
    )


def _wait_until_us(target_us):
    """Busy-wait until ticks_us() reaches target_us to eliminate Python overhead drift."""
    while time.ticks_diff(target_us, time.ticks_us()) > 0:
        pass


def uart_write_byte(byte, guard_bits=2):
    """Bit-bang one 8N1 byte onto ui_in[0] (uart_rx) using exact ticks_us deadlines."""
    t_next = time.ticks_us()

    # Start bit (LOW)
    _rx_pin.value(0)
    t_next = time.ticks_add(t_next, _bit_us)
    _wait_until_us(t_next)

    # 8 data bits, LSB first
    for i in range(8):
        _rx_pin.value((byte >> i) & 1)
        t_next = time.ticks_add(t_next, _bit_us)
        _wait_until_us(t_next)

    # Stop bit (HIGH) + optional inter-byte guard
    _rx_pin.value(1)
    if guard_bits > 0:
        t_next = time.ticks_add(t_next, _bit_us * guard_bits)
        _wait_until_us(t_next)


def uart_read_byte(timeout_ms=500):
    """Sample one 8N1 byte from uo_out[0] (uart_tx). Returns int or None on timeout."""
    deadline = time.ticks_add(time.ticks_ms(), timeout_ms)

    # Wait for start bit (falling edge / LOW)
    while _tx_pin.value() == 1:
        if time.ticks_diff(deadline, time.ticks_ms()) <= 0:
            return None

    t_start = time.ticks_us()
    # Sample at middle of bit 0 (1.5 bit times from start edge)
    t_sample = time.ticks_add(t_start, _bit_us + (_bit_us // 2))

    val = 0
    for i in range(8):
        _wait_until_us(t_sample)
        if _tx_pin.value():
            val |= 1 << i
        t_sample = time.ticks_add(t_sample, _bit_us)

    # Wait through stop bit
    _wait_until_us(t_sample)
    return val


def send_cmd(cmd, addr=0, data=0, expect_resp=False, timeout_ms=500):
    """Send a 3-byte SimProc command packet and optionally read 1 response byte."""
    uart_write_byte(cmd)
    uart_write_byte(addr)
    uart_write_byte(data, guard_bits=0 if expect_resp else 2)
    if expect_resp:
        return uart_read_byte(timeout_ms=timeout_ms)
    return None


def ping():
    """Send CMD_PING (0xF0); expects 0xAA."""
    return send_cmd(CMD_PING, 0, 0, expect_resp=True)


MEM_SIZE = 64

EXAMPLES = {
    "3bc": {
        "pc": 0x20,
        "segments": [
            (0x00, [0x00, 0x00, 0x00]),
            (
                0x20,
                [
                    0x06, 0x56, 0xA6, 0xF6, 0x0F, 0x84, 0x06, 0xC7,
                    0x3B, 0x42, 0x64, 0x1A, 0xC1, 0x24, 0xC0, 0xE4,
                    0xC2, 0x2A, 0x26, 0x81, 0x24, 0xC0, 0xE4, 0xC2,
                    0x26, 0x81,
                ],
            ),
        ],
    },
}


def write(data, addr=0):
    """Write a single byte (int) or a sequence (list/tuple/bytes/bytearray) starting at addr."""
    if isinstance(data, int):
        if not (0 <= addr < MEM_SIZE):
            raise ValueError("Address out of 64-byte RAM bounds (0..63)")
        send_cmd(CMD_WRITE, addr, data & 0xFF, expect_resp=False)
        return 1

    if addr < 0 or addr + len(data) > MEM_SIZE:
        raise ValueError("Write out of 64-byte RAM bounds (0..63)")
    for i, b in enumerate(data):
        send_cmd(CMD_WRITE, addr + i, b & 0xFF, expect_resp=False)
    return len(data)


def read(addr=0, length=1):
    """Read 1 byte (returns int) or `length` bytes (returns list[int]) starting at addr."""
    if addr < 0 or length < 1 or addr + length > MEM_SIZE:
        raise ValueError("Read out of 64-byte RAM bounds (0..63)")
    if length == 1:
        return send_cmd(CMD_READ, addr, 0, expect_resp=True)
    return [send_cmd(CMD_READ, addr + i, 0, expect_resp=True) for i in range(length)]


def dump(addr=0, length=MEM_SIZE):
    """Read and pretty-print SimProc RAM in 8-byte hex rows."""
    if length == 1:
        data = [read(addr, 1)]
    else:
        data = read(addr, length)
    for row in range(0, len(data), 8):
        chunk = data[row : row + 8]
        hex_str = " ".join(
            "{:02X}".format(b) if b is not None else "??" for b in chunk
        )
        print("0x{:02X}: {}".format(addr + row, hex_str))
    return data


def load(program, addr=0, verify=True):
    """Write a program to RAM, optionally verify readback, and set PC to addr."""
    write(program, addr=addr)
    if verify:
        got = [read(addr, 1)] if len(program) == 1 else read(addr, len(program))
        expected = [b & 0xFF for b in program]
        if got != expected:
            raise AssertionError("Program verify failed")
    set_pc(addr)


def example(name="3bc", run_now=False, verify=True):
    """Load a built-in example program (e.g. '3bc'), set PC, and optionally run it."""
    if name not in EXAMPLES:
        raise ValueError("Unknown example '{}'. Available: {}".format(name, list(EXAMPLES.keys())))
    ex = EXAMPLES[name]
    for seg_addr, seg_bytes in ex["segments"]:
        write(seg_bytes, addr=seg_addr)
        if verify:
            got = [read(seg_addr, 1)] if len(seg_bytes) == 1 else read(seg_addr, len(seg_bytes))
            if got != seg_bytes:
                raise AssertionError("Verify failed at 0x{:02X}".format(seg_addr))
    set_pc(ex["pc"])
    if run_now:
        run()


def set_pc(addr):
    """Set SimProc program counter."""
    send_cmd(CMD_SET_PC, addr & 0xFF, 0, expect_resp=False)


def get_pc():
    """Read SimProc program counter."""
    return send_cmd(CMD_GET_PC, 0, 0, expect_resp=True)


def step():
    """Single-step SimProc by one instruction/cycle."""
    send_cmd(CMD_STEP, 0, 0, expect_resp=False)


def run():
    """Start continuous SimProc execution."""
    send_cmd(CMD_RUN, 0, 0, expect_resp=False)


def halt():
    """Halt SimProc execution."""
    send_cmd(CMD_HALT, 0, 0, expect_resp=False)


def status():
    """Return (halt, done) flags from uo_out[1] and uo_out[2]."""
    return {"halt": int(tt.uo_out[1]), "done": int(tt.uo_out[2])}


def run_bringup_tests():
    """Run progressive bring-up checks against tt_um_ieeeuoftasic_simproc."""
    print("1) Testing CMD_PING (expect 0xAA)...")
    resp = ping()
    print("   ping ->", hex(resp) if resp is not None else "TIMEOUT")
    assert resp == 0xAA, "Ping failed (expected 0xAA)"

    print("2) Testing RAM write/read roundtrip...")
    test_vec = [(0x00, 0x12), (0x05, 0x42), (0x3F, 0xA5)]
    for addr, val in test_vec:
        write(val, addr)
    for addr, expected in test_vec:
        got = read(addr)
        print("   addr 0x{:02X}: wrote 0x{:02X}, read {}".format(
            addr, expected, hex(got) if got is not None else "TIMEOUT"
        ))
        assert got == expected, "RAM mismatch at addr 0x{:02X}".format(addr)

    print("3) Testing PC set/get/step...")
    set_pc(0x00)
    pc0 = get_pc()
    print("   PC after set_pc(0x00):", hex(pc0) if pc0 is not None else "TIMEOUT")
    assert pc0 == 0x00, "Expected PC == 0x00"

    step()
    pc1 = get_pc()
    print("   PC after step():", hex(pc1) if pc1 is not None else "TIMEOUT")

    print("4) Status flags:", status())
    print("All bring-up checks passed!")
