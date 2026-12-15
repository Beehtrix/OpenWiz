import json
from pathlib import Path
import struct
import sys
import zlib


def image_size(path):
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("expected PNG")
    offset = 8
    width, height = None, None
    while offset + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + length + 12
        if end > len(data) or zlib.crc32(data[offset + 4:end - 4]) != int.from_bytes(data[end - 4:end], "big"):
            raise ValueError("incomplete or damaged PNG")
        if offset == 8 and kind == b"IHDR" and length == 13:
            width, height = struct.unpack_from(">II", data, offset + 8)
        if kind == b"IEND" and length == 0 and end == len(data) and width and height:
            return width, height
        offset = end
    raise ValueError("missing PNG header or end")


def verify(root):
    packet = json.loads((root / "content.json").read_text(encoding="utf-8"))
    if packet["section_order"] != ["Now", "Most wanted", "Next"]:
        raise ValueError("wrong packet section order")
    variants = {"empty", "zero_vote", "long_title", "sparse", "missing_data"}
    if set(packet["variants"]) != variants:
        raise ValueError("missing packet cases")
    dimensions = []
    for name, portrait in (("phone", True), ("desktop", False)):
        try:
            width, height = image_size(root / f"{name}.png")
        except (OSError, ValueError) as exc:
            raise ValueError(f"{name}.png could not be read and verified") from exc
        if width == height or (width < height) != portrait:
            raise ValueError(f"{name}.png has the wrong orientation")
        dimensions.append(f"{name} {width} x {height}")
    print("verified:", ", ".join(dimensions))


if __name__ == "__main__":
    try:
        verify(Path(sys.argv[1]) if len(sys.argv) == 2 else Path(__file__).resolve().parent)
    except (OSError, ValueError, KeyError) as exc:
        sys.exit(f"roadmap targets: {exc}")
