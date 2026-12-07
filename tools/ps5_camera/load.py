import ctypes as c
import hashlib
from pathlib import Path
import sys

image = Path(__file__).with_name('firmware.bin').read_bytes()
assert hashlib.sha256(image).hexdigest() == '10af1aee76fe0057a88db7ebf5f3ebf32430633effb93722be4cd0a9ed4fce54'
usb = c.CDLL('libusb-1.0.so.0')
usb.libusb_init.argtypes = [c.POINTER(c.c_void_p)]
usb.libusb_exit.argtypes = [c.c_void_p]
usb.libusb_open_device_with_vid_pid.argtypes = [c.c_void_p, c.c_uint16, c.c_uint16]
usb.libusb_open_device_with_vid_pid.restype = c.c_void_p
usb.libusb_claim_interface.argtypes = [c.c_void_p, c.c_int]
usb.libusb_close.argtypes = [c.c_void_p]
usb.libusb_control_transfer.argtypes = [c.c_void_p, c.c_uint8, c.c_uint8, c.c_uint16, c.c_uint16, c.c_void_p, c.c_uint16, c.c_uint]
ctx = c.c_void_p()
if usb.libusb_init(c.byref(ctx)) != 0:
    sys.exit('Impossibile inizializzare USB.')
dev = usb.libusb_open_device_with_vid_pid(ctx, 0x05a9, 0x0580)
try:
    if not dev:
        sys.exit('Dispositivo USB Boot non accessibile.')
    result = usb.libusb_claim_interface(dev, 0)
    if result:
        sys.exit(f'Interfaccia non accessibile ({result}).')
    for offset in range(0, len(image), 512):
        chunk = image[offset:offset+512]
        result = usb.libusb_control_transfer(dev, 0x40, 0, offset % 65536, 0x14 + offset // 65536, chunk, len(chunk), 1500)
        if result != len(chunk):
            sys.exit(f'Errore di trasferimento a {offset}: {result}')
    print('Esito attivazione:', usb.libusb_control_transfer(dev, 0x40, 0, 0x2200, 0x8018, b'\x5b', 1, 1500))
finally:
    if dev:
        usb.libusb_close(dev)
    usb.libusb_exit(ctx)
