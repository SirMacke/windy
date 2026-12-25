"""AM2320 frame decoding, checked against the datasheet linked in the README."""
import pytest

from sensors import am2320

# Reply: function code, byte count, humidity (2), temperature (2), CRC (2, low byte first)
DATASHEET_FRAME = "03 04 01 F4 00 FA 31 A5"  # 50.0 %RH, 25.0 C


@pytest.fixture
def read(monkeypatch):
    """Return a function that reads the sensor while the I2C bus replies with the given bytes."""

    class FakeBus:
        reply = []

        def __init__(self, bus_number):
            pass

        def write_byte(self, address, value):
            raise OSError("a sleeping AM2320 does not acknowledge")

        def write_i2c_block_data(self, address, register, data):
            assert (address, register, data) == (0x5C, 0x03, [0x00, 0x04])

        def read_i2c_block_data(self, address, register, length):
            return self.reply[:length]

    monkeypatch.setattr(am2320, "SMBus", FakeBus)
    monkeypatch.setattr(am2320.time, "sleep", lambda seconds: None)

    def _read(frame):
        FakeBus.reply = list(bytes.fromhex(frame))
        return am2320.AM2320().read_data()

    return _read


@pytest.mark.parametrize(
    "frame, temperature, humidity",
    [
        (DATASHEET_FRAME, 25.0, 50.0),
        ("03 04 03 39 01 15 E1 FE", 27.7, 82.5),  # the datasheet's second example
        ("03 04 02 58 80 32 91 96", -5.0, 60.0),
        ("03 04 02 58 80 01 D1 83", -0.1, 60.0),
        ("03 04 02 58 00 00 71 83", 0.0, 60.0),
    ],
)
def test_good_frame(read, frame, temperature, humidity):
    assert read(frame) == (temperature, humidity)


@pytest.mark.parametrize(
    "frame",
    [
        "FF FF FF FF FF FF FF FF",  # nothing drives the bus
        "00 00 00 00 00 00 00 00",
        "03 04 01 F4 00 FB 31 A5",  # one flipped data bit
        "03 04 01 F4 00 FA A5 31",  # CRC bytes swapped
        "03 02 01 F4 00 FA B9 A5",  # valid CRC, wrong byte count
        "03 04 01 F4 00 FA",  # short reply
    ],
)
def test_bad_frame_is_a_failed_read(read, frame):
    assert read(frame) == (None, None)
