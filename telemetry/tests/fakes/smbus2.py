"""Stands in for smbus2, so that index.py can run as a real program without a Raspberry Pi."""
import os


class SMBus:
    def __init__(self, bus):
        fault = os.environ.get("FAKE_SMBUS_FAULT")
        if fault == "missing":
            raise FileNotFoundError(2, "No such file or directory", f"/dev/i2c-{bus}")
        if fault == "crash":
            os._exit(3)

    def write_byte(self, address, value):
        pass

    def write_i2c_block_data(self, address, register, data):
        pass

    def read_i2c_block_data(self, address, register, length):
        # 25.0 C and 50.0 %RH: the example frame in the AM2320 datasheet
        return [0x03, 0x04, 0x01, 0xF4, 0x00, 0xFA, 0x31, 0xA5]
