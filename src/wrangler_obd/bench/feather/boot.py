# Wrangler bench: turn on the second USB serial port that the PC program talks to.
# (The first one stays the normal CircuitPython console.) Takes effect after a reset.
import usb_cdc

usb_cdc.enable(console=True, data=True)
