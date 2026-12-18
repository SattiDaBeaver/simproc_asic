# Testing SimProc (`tt_um_ieeeuoftasic_simproc`) via TinyTapeout MicroPython REPL

This guide explains how to initialize, test, and run programs on the **SimProc** ASIC (`ttsky25b`, slot `642`) using [simproc.py](simproc.py) on the TinyTapeout demo board.

---

## 1. Pinout & Baud Rate Mapping

| Port | Signal | Direction (RP2 side) | Notes |
| :--- | :--- | :--- | :--- |
| `ui_in[0]` | `uart_rx` | Output | Idle HIGH (`1`) |
| `ui_in[7:1]` | Unused | — | — |
| `uo_out[0]` | `uart_tx` | Input | Idle HIGH (`1`) |
| `uo_out[1]` | `halt` | Input | `1` when halted |
| `uo_out[2]` | `done` | Input | `1` when done |
| `uo_out[7:3]` | Unused | — | — |
| `uio[7:0]` | `clk_per_bit[9:2]` | Output | `uio_oe_pico = 0xFF`; effective `clk_per_bit = uio_in * 4` |

The UART baud rate is:
$$\text{baud} = \frac{f_{\text{clk}}}{\text{uio\_in} \times 4}$$

By default, `sp.setup()` uses `clk_hz = 100_000` and `clk_per_bit = 200` (`uio_in = 50`), giving **500 baud** (`2000 µs/bit`) for reliable bit-banged UART in MicroPython.

---

## 2. Connect to the Board

Open any serial terminal (PuTTY, Tera Term, VS Code Serial Monitor, or `mpremote`) on your board's COM port (e.g., **`COM6`**) at **115200 baud** to reach the MicroPython `>>>` prompt.

*(If you ever re-flash the board or use a new board, copy the script onto flash first:)*
```bash
mpremote connect COM6 fs cp software/simproc.py :/simproc.py
```

And in `/config.ini` on the board, ensure SimProc is selected:
```ini
[DEFAULT]
project = tt_um_ieeeuoftasic_simproc

[tt_um_ieeeuoftasic_simproc]
mode = ASIC_RP_CONTROL
clock_frequency = 100000
ui_in = 1
uio_oe_pico = 0xff
uio_in = 50
```

---

## 3. Quick Bring-Up Check

In the MicroPython REPL:
```python
import simproc as sp

sp.setup()               # Configures pins, clock, and pulses reset
sp.run_bringup_tests()   # Tests ping, RAM write/read, PC set/get/step, and status flags
```

Expected output:
```text
SimProc ready: clk=100000 Hz, uio_in=50, clk_per_bit=200, baud=500 (2000 us/bit)
1) Testing CMD_PING (expect 0xAA)...
   ping -> 0xaa
2) Testing RAM write/read roundtrip...
   addr 0x00: wrote 0x12, read 0x12
   addr 0x05: wrote 0x42, read 0x42
   addr 0x3F: wrote 0xA5, read 0xa5
3) Testing PC set/get/step...
   PC after set_pc(0x00): 0x0
   PC after step(): 0x1
4) Status flags: {'halt': 1, 'done': 0}
All bring-up checks passed!
```

---

## 4. Trying the Built-In 3-Byte Counter (`3bc`)

1. **Load the example** (zeros `0x00..0x02`, loads `.text` at `0x20`, sets `PC = 0x20`):
   ```python
   sp.example("3bc")
   ```
2. **Single-step and inspect `PC` + the 3 counter bytes in one line** (repeat a few times):
   ```python
   sp.step(); print("PC:", hex(sp.get_pc()), "Bytes:", [hex(b) for b in sp.read(0x00, 3)])
   ```
3. **Run continuously and halt** to watch the counter advance:
   ```python
   import time
   sp.run(); time.sleep_ms(100); sp.halt(); sp.dump(0x00, 3)
   ```
4. **Approximate timing at 100 kHz:**
   - **Byte 0 (`0x00`, LSB +1):** ~160–200 µs (4 instructions)
   - **Byte 1 (`0x01`, every 256 counts):** ~25 ms observed (~41–52 ms at 4–5 cycles/instr)
   - **Byte 2 (`0x02`, every 65,536 counts):** ~6.4 s observed (~10.6–13.2 s at 4–5 cycles/instr)

---

## 5. Loading & Running Custom Programs

1. **Assemble** your `.s` program (e.g. `software/examples/main.s`) using `software/assembler/assemble.exe` to get up to 64 machine-code bytes.
2. **Write the program** into SimProc's 64-byte RAM (automatically verifies and sets PC):
   ```python
   # Load a built-in example (e.g. 3-byte counter from software/examples/3BC_labels)
   sp.example("3bc")

   # Or load your own assembled bytes:
   prog = [0x0F, 0x00, 0x06, 0x07]
   sp.load(prog)
   ```
   *(Or use `sp.write(data, addr=0)` directly for a single byte or a list of bytes.)*
3. **Single-step or run:**
   ```python
   # Option A: Single-step
   sp.step()
   print("PC:", hex(sp.get_pc()), "Status:", sp.status())

   # Option B: Run continuously
   sp.run()
   print("Status:", sp.status())   # {'halt': ..., 'done': ...}
   sp.halt()
   ```
4. **Read back memory:**
   ```python
   sp.dump(0x00, 16)          # pretty-prints 16 bytes in hex rows
   data = sp.read(0x00, 16)   # returns list[int]
   byte = sp.read(0x05)       # returns single int
   ```

---

## 6. Function Reference (`simproc`)

| Function | UART Opcode | Description |
| :--- | :--- | :--- |
| `sp.setup(clk_hz=100_000, clk_per_bit=200)` | — | Enables project, sets pins/clock, resets chip |
| `sp.ping()` | `0xF0` (`CMD_PING`) | Returns `0xAA` if UART & clock are working |
| `sp.write(data, addr=0)` | `0x5C` (`CMD_WRITE`) | Writes a single `int` or `list`/`bytes` starting at `addr` |
| `sp.read(addr=0, length=1)` | `0xA3` (`CMD_READ`) | Reads 1 byte (`int`) or `length` bytes (`list[int]`) |
| `sp.dump(addr=0, length=64)` | `0xA3` (`CMD_READ`) | Pretty-prints RAM in 8-byte hex rows |
| `sp.load(program, addr=0, verify=True)` | `0x5C`/`0xA3`/`0x99` | Writes program, verifies readback, sets PC |
| `sp.example(name="3bc", run_now=False, verify=True)` | `0x5C`/`0xA3`/`0x99` | Loads built-in example (e.g. `"3bc"`), sets PC, optionally runs |
| `sp.set_pc(addr)` | `0x99` (`CMD_SET_PC`) | Sets program counter |
| `sp.get_pc()` | `0xB2` (`CMD_GET_PC`) | Returns current program counter |
| `sp.step()` | `0x6D` (`CMD_STEP`) | Single-steps CPU |
| `sp.run()` | `0x3F` (`CMD_RUN`) | Starts continuous execution |
| `sp.halt()` | `0xC7` (`CMD_HALT`) | Halts execution |
| `sp.status()` | — | Reads `{'halt': uo_out[1], 'done': uo_out[2]}` |
