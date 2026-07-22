"""
Diagnostic: sends real-time ESC/POS status queries (DLE EOT n) directly to
the printer and reports whatever comes back. The TM-U325D manual explicitly
states "EOT and DLE ENQ are disabled" for this model - this script exists
to find out empirically whether that's actually true on this specific unit,
rather than trusting the manual's blanket statement.

Run this on r-triy itself, with the venv active:
    source ~/benco-printer/bin/activate
    python3 test_paper_status.py
"""
import serial
import time

PORT = '/dev/ttyUSB0'
BAUD = 9600

# DLE EOT n - "Transmit real-time status" - four documented variants
QUERIES = {
    1: "Printer status (online/offline, cover open, etc.)",
    2: "Off-line status (cover open, paper feed by button, paper end, error)",
    3: "Error status (mechanical error, autocutter error, unrecoverable error)",
    4: "Paper sensor status (near-end and paper-end sensors specifically)",
}

def main():
    ser = serial.Serial(
        port=PORT,
        baudrate=BAUD,
        bytesize=serial.EIGHTBITS,
        parity=serial.PARITY_NONE,
        stopbits=serial.STOPBITS_ONE,
        dsrdtr=True,
        timeout=1.5,
    )

    print(f"Connected to {PORT}. Querying real-time status (DLE EOT n)...\n")

    any_response = False
    for n, description in QUERIES.items():
        query = bytes([0x10, 0x04, n])  # DLE EOT n
        ser.reset_input_buffer()
        ser.write(query)
        time.sleep(0.2)
        response = ser.read(8)  # read whatever's waiting, up to 8 bytes

        print(f"DLE EOT {n}  ({description})")
        if response:
            any_response = True
            bits = format(response[0], '08b')
            print(f"  raw bytes: {response.hex(' ')}")
            print(f"  first byte as bits: {bits}")
        else:
            print("  no response (timed out)")
        print()

    ser.close()

    print("---")
    if any_response:
        print("At least one query got a real response - status querying IS live on this unit,")
        print("despite the manual's blanket 'EOT and DLE ENQ are disabled' statement.")
        print("If DLE EOT 4 responded, bit 5 of that byte is the documented paper-end flag.")
    else:
        print("No response to any query - this confirms the manual's note. Status querying")
        print("appears genuinely disabled on this unit, likely fixed by firmware/hardware")
        print("rather than something togglable via DIP switch. The RECEIPT OUT LED remains")
        print("the only confirmed paper-end signal, and it isn't readable over this connection.")

if __name__ == "__main__":
    main()
