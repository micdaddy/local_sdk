"""Zero-dependency LAN URL and terminal Unicode QR code generator."""

from __future__ import annotations

import argparse
import socket
import sys

_CAPACITIES_L = {1: 17, 2: 32, 3: 53, 4: 78}
_EC_CW_L = {1: 7, 2: 10, 3: 15, 4: 20}
_TOTAL_CW = {1: 26, 2: 44, 3: 70, 4: 100}
_ALIGN = {1: (), 2: (6, 18), 3: (6, 22), 4: (6, 26)}
_FORMAT_INFO_L_0 = 0x77C4


def get_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def build_mobile_url(
    port: int = 8081, path: str = "", scheme: str = "http", host: str | None = None
) -> str:
    h = host or get_lan_ip()
    p = f"/{path.lstrip('/')}" if path else ""
    return f"{scheme}://{h}:{port}{p}"


def _gf_mul(a: int, b: int) -> int:
    res = 0
    while b:
        if b & 1:
            res ^= a
        a = (a << 1) ^ (0x11D if a & 0x80 else 0)
        b >>= 1
    return res


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    poly = [1]
    for i in range(ec_len):
        root = 1
        for _ in range(i):
            root = _gf_mul(root, 2)
        nxt = [0] * (len(poly) + 1)
        for j, c in enumerate(poly):
            nxt[j] ^= c
            nxt[j + 1] ^= _gf_mul(c, root)
        poly = nxt
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        if rem[i]:
            for j in range(1, len(poly)):
                rem[i + j] ^= _gf_mul(poly[j], rem[i])
    return rem[len(data) :]


def encode_qr_matrix(text: str) -> list[list[int]]:
    raw = text.encode("utf-8")
    ver = next((v for v, cap in _CAPACITIES_L.items() if len(raw) <= cap), None)
    if ver is None:
        raise ValueError(f"URL too long ({len(raw)} bytes); max supported is 78 bytes.")
    data_cw = _TOTAL_CW[ver] - _EC_CW_L[ver]
    bits = [0, 1, 0, 0] + [(len(raw) >> i) & 1 for i in range(7, -1, -1)]
    for b in raw:
        bits.extend((b >> i) & 1 for i in range(7, -1, -1))
    bits.extend([0] * min(4, data_cw * 8 - len(bits)))
    bits.extend([0] * ((8 - len(bits) % 8) % 8))
    cw = [sum(bits[i + k] << (7 - k) for k in range(8)) for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    while len(cw) < data_cw:
        cw.append(pad[(len(cw) - len(bits) // 8) % 2])
    stream = [
        (c >> i) & 1 for c in (cw + _rs_remainder(cw, _EC_CW_L[ver])) for i in range(7, -1, -1)
    ]
    sz = 17 + 4 * ver
    grid: list[list[int]] = [[0] * sz for _ in range(sz)]
    res = [[False] * sz for _ in range(sz)]

    def put(r: int, c: int, v: int) -> None:
        grid[r][c], res[r][c] = v, True

    for r0, c0 in ((0, 0), (0, sz - 7), (sz - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                if 0 <= r0 + dr < sz and 0 <= c0 + dc < sz:
                    dk = (
                        0 <= dr <= 6
                        and 0 <= dc <= 6
                        and (dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4))
                    )
                    put(r0 + dr, c0 + dc, int(dk))
    for ac in _ALIGN[ver]:
        for ar in _ALIGN[ver]:
            if not res[ar][ac]:
                for dr in range(-2, 3):
                    for dc in range(-2, 3):
                        put(ar + dr, ac + dc, int(max(abs(dr), abs(dc)) != 1))
    for i in range(8, sz - 8):
        put(6, i, int(i % 2 == 0))
        put(i, 6, int(i % 2 == 0))
    put(sz - 8, 8, 1)
    f1 = [(8, c) for c in (0, 1, 2, 3, 4, 5, 7, 8)] + [(r, 8) for r in (7, 5, 4, 3, 2, 1, 0)]
    f2 = [(sz - 1 - i, 8) for i in range(7)] + [(8, sz - 8 + i) for i in range(8)]
    for i in range(15):
        bit = (_FORMAT_INFO_L_0 >> i) & 1
        put(*f1[i], bit)
        put(*f2[i], bit)
    idx, up, col = 0, True, sz - 1
    while col > 0:
        col -= 1 if col == 6 else 0
        for r in range(sz - 1, -1, -1) if up else range(sz):
            for dc in (0, -1):
                if not res[r][col + dc]:
                    b = stream[idx] if idx < len(stream) else 0
                    idx += 1
                    grid[r][col + dc] = b ^ int((r + col + dc) % 2 == 0)
        up, col = not up, col - 2
    return grid


def render_qr_terminal(matrix: list[list[int]], border: int = 2) -> str:
    sz = len(matrix) + border * 2
    pad = [[0] * sz for _ in range(sz)]
    for r, row in enumerate(matrix):
        for c, val in enumerate(row):
            pad[r + border][c + border] = val
    glyphs = {(0, 0): "█", (0, 1): "▀", (1, 0): "▄", (1, 1): " "}
    lines = []
    for r in range(0, sz, 2):
        lines.append(
            "".join(glyphs[(pad[r][c], pad[r + 1][c] if r + 1 < sz else 0)] for c in range(sz))
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Print LAN URL and QR code for mobile testing.")
    ap.add_argument("port", nargs="?", type=int, default=8081)
    ap.add_argument("--path", default="")
    ap.add_argument("--scheme", default="http")
    ap.add_argument("--host", default=None)
    args = ap.parse_args(argv)
    url = build_mobile_url(port=args.port, path=args.path, scheme=args.scheme, host=args.host)
    print(f"Mobile Preview URL: {url}\n{render_qr_terminal(encode_qr_matrix(url))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
