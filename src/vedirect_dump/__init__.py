import logging
import time
from pathlib import Path

from vedirect_m8.vedirect import Vedirect

logger = logging.getLogger(__name__)


class CheckedVedirect(Vedirect):
    """Vedirect that drops a block whose checksum does not match.

    vedirect_m8 (1.3.4) checks the checksum, but on a mismatch it only resets the sum and keeps
    the block's fields: they end up in the next valid block, so a corrupted value ("V\\t1288"
    for 12880 mV, read as 1.288 V) or key ("\\x00LOAD") is returned as if the device had sent
    it. The same happens with the partial block read when a query starts in the middle of one.
    And the block after a HEX frame never matched its checksum, because the "\\r" that ends
    the frame was not counted.
    """

    def input_read(self, byte):
        in_checksum = self.state == self.IN_CHECKSUM
        in_hex = self.state == self.HEX
        packet = super().input_read(byte)
        if in_hex and self.state == self.WAIT_HEADER:
            # The "\r" that ends a HEX frame starts the next block: count it, or that block's
            # checksum never matches
            self.bytes_sum = ord(byte)
        if packet is None and (in_checksum or self.state == self.HEX):
            if in_checksum and self.dict:
                logger.debug("Dropping a block with a bad checksum: %s", self.dict)
            self.dict = {}
        return packet


cs_mapping: dict[str, str] = {
    "0": "Off",
    "2": "Fault",
    "3": "Bulk",
    "4": "Absorption",
    "5": "Float",
    "7": "Equalize (manual)",
    "245": "Starting-up",
    "247": "Auto equalize / Recondition",
    "252": "External Control",
}

mppt_mapping: dict[str, str] = {
    "0": "Off",
    "1": "Voltage or current limited",
    "2": "MPP Tracker active",
}

or_mapping: dict[str, str] = {
    "0x00000001": "No input power",
    "0x00000002": "Switched off (power switch)",
    "0x00000004": "Switched off (device mode register)",
    "0x00000008": "Remote input",
    "0x00000010": "Protection active",
    "0x00000020": "Paygo",
    "0x00000040": "BMS",
    "0x00000080": "Engine shutdown detection",
    "0x00000100": "Analysing input voltage",
}

err_mapping: dict[str, str] = {
    "0": "No error",
    "2": "Battery voltage too high",
    "17": "Charger temperature too high",
    "18": "Charger over current",
    "19": "Charger current reversed",
    "20": "Bulk time limit exceeded",
    "21": "Current sensor issue (sensor bias/sensor broken)",
    "26": "Terminals overheated",
    "28": "Converter issue (dual converter models only)",
    "33": "Input voltage too high (solar panel)",
    "34": "Input current too high (solar panel)",
    "38": "Input shutdown (due to excessive battery voltage)",
    "39": "Input shutdown (due to current flow during off mode)",
    "65": "Lost communication with one of devices",
    "66": "Synchronised charging device configuration issue",
    "67": "BMS connection lost",
    "68": "Network misconfigured",
    "116": "Factory calibration data lost",
    "117": "Invalid/incompatible firmware",
    "119": "User settings invalid",
}

unknown = "Unknown"


def map_keys(packet) -> dict[str, int | float | str]:
    data = {}
    for key, value in packet.items():
        # trim null-terminated strings
        value = value.split("\x00")[0]

        try:
            # Meanings can be found in https://www.victronenergy.com/upload/documents/VE.Direct-Protocol-3.33.pdf
            match key:
                case "PID":
                    data["Product ID"] = value
                case "FW":
                    data["Firmware version"] = int(value) / 100
                case "SER#":
                    data["Serial number"] = value
                case "V":
                    data["Channel 1 voltage (V)"] = int(value) * 0.001
                case "I":
                    data["Channel 1 current (A)"] = int(value) * 0.001
                case "VPV":
                    data["Input Voltage (V)"] = int(value) * 0.001
                case "PPV":
                    data["Input power (W)"] = int(value)
                case "IL":
                    data["Load output actual current"] = int(value) * 0.001
                case "H19":
                    data["Yield total (kWh)"] = float(value) * 0.01
                case "H20":
                    data["Yield today (kWh)"] = float(value) * 0.01
                case "H21":
                    data["Maximum power today (W)"] = int(value)
                case "H22":
                    data["Yield yesterday (kWh)"] = float(value) * 0.01
                case "H23":
                    data["Maximum power yesterday (W)"] = int(value)
                case "HSDS":
                    data["Day sequence number"] = int(value)
                case "CS":
                    data["Operation state"] = cs_mapping.get(value, unknown)
                case "MPPT":
                    data["Tracker operation mode"] = mppt_mapping.get(value, unknown)
                case "OR":
                    data["Off reason"] = or_mapping.get(value, unknown)
                case "ERR":
                    data["Error code"] = err_mapping.get(value, unknown)
                case "LOAD":
                    data["Load output status"] = "On" if value == "0" else "Off"
                case _:
                    logger.warning("Key is not known [{key=%s}, {value=%s}]", key, value)
                    data[key] = value
        except Exception as ex:
            logger.warning("Exception parsing value [{key=%s}, {value=%s}], %s", key, value, ex)

    return data


def query_device(serial_port: str = "/dev/ttyUSBvd0", retries=3) -> dict[str, int | float | str]:
    # vedirect_m8 only accepts ttyUSB0, ttyACM0, etc. Resolve symlinks (e.g. /dev/ttyUSBvd0
    # from udev) so the library gets the real device path.
    port = str(Path(serial_port).resolve())
    ve = CheckedVedirect(serial_conf={"serial_port": port}, max_packet_blocks=None)

    retry = 0
    while retry < retries:
        try:
            packet = ve.read_global_packet()
            if not packet:
                retry += 1
                logger.warning("No Data on try %s/%s", retry, retries)
                continue

            data: dict[str, int | float | str] = map_keys(packet)
            return data
        except Exception as ex:
            retry += 1
            logger.warning("Exception on try %s/%s: %s", retry, retries, ex)

            if retry >= retries:
                raise ex

            # sleep to wait for more serial data
            time.sleep(1)

    raise RuntimeError("No tries have been allowed for queryin the device. Please adjust retries parameter.")
