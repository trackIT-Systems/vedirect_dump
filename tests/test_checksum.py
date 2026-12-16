import pytest
from vedirect_m8.vedirect import Vedirect

from vedirect_dump import CheckedVedirect


def block(fields: list[tuple[str, str]], valid: bool = True) -> bytes:
    """A VE.Direct text block with its checksum byte (wrong on purpose if not valid)."""
    data = b"".join(b"\r\n" + k.encode() + b"\t" + v.encode() for k, v in fields) + b"\r\nChecksum\t"
    checksum = (-sum(data)) % 256
    return data + bytes([checksum if valid else (checksum + 1) % 256])


def feed(ve: Vedirect, data: bytes) -> list[dict]:
    packets = []
    for i in range(len(data)):
        packet = ve.input_read(data[i : i + 1])
        if packet is not None:
            packets.append(dict(packet))
            ve.init_data_read()
    return packets


@pytest.fixture
def reader(monkeypatch):
    def make(cls):
        monkeypatch.setattr(Vedirect, "init_settings", lambda self, **kwargs: None)
        return cls(serial_conf={}, max_packet_blocks=None)

    return make


GOOD = [("PID", "0xA075"), ("V", "12880"), ("LOAD", "OFF"), ("HSDS", "162")]
BAD = [("V", "1288"), ("\x00LOAD", "ON"), ("HSDS", "1")]


def test_a_valid_block_is_returned(reader):
    assert feed(reader(CheckedVedirect), block(GOOD)) == [dict(GOOD)]


def test_the_fields_of_a_bad_block_do_not_leak_into_the_next_one(reader):
    stream = block(BAD, valid=False) + block(GOOD)
    # vedirect_m8 alone returns the next valid block mixed with the bad one's fields
    assert feed(reader(Vedirect), stream)[0]["\x00LOAD"] == "ON"
    assert feed(reader(CheckedVedirect), stream) == [dict(GOOD)]


def test_a_partial_block_at_the_start_is_dropped(reader):
    stream = block(GOOD)[7:] + block(GOOD)
    assert feed(reader(CheckedVedirect), stream) == [dict(GOOD)]


def test_a_hex_frame_between_blocks_is_skipped(reader):
    stream = block(GOOD) + b":A0102000543\n" + block(GOOD)
    assert feed(reader(CheckedVedirect), stream) == [dict(GOOD), dict(GOOD)]
