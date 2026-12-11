"""纯 Python 标准 QR Code SVG 生成器（Byte 模式 ECC-L，零外部依赖）。"""

from __future__ import annotations

import html

# Version 1..14 (ECC Level L) 数据容量（字节数）与纠错码字数表
# (version, total_data_codewords, ec_codewords_per_block, num_blocks_g1, data_cw_g1, num_blocks_g2, data_cw_g2)
_QR_SPECS: tuple[tuple[int, int, int, int, int, int, int], ...] = (
    (1, 19, 7, 1, 19, 0, 0),
    (2, 34, 10, 1, 34, 0, 0),
    (3, 55, 15, 1, 55, 0, 0),
    (4, 80, 20, 1, 80, 0, 0),
    (5, 108, 26, 1, 108, 0, 0),
    (6, 136, 18, 2, 68, 0, 0),
    (7, 156, 20, 2, 78, 0, 0),
    (8, 194, 24, 2, 97, 0, 0),
    (9, 232, 30, 2, 116, 0, 0),
    (10, 274, 18, 2, 68, 2, 69),
    (11, 324, 20, 4, 81, 0, 0),
    (12, 370, 24, 2, 92, 2, 93),
    (13, 428, 26, 4, 107, 0, 0),
    (14, 461, 30, 3, 115, 1, 116),
)

_ALIGNMENT_POSITIONS: dict[int, tuple[int, ...]] = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
    7: (6, 22, 38),
    8: (6, 24, 42),
    9: (6, 26, 46),
    10: (6, 28, 50),
    11: (6, 30, 54),
    12: (6, 32, 58),
    13: (6, 34, 62),
    14: (6, 26, 46, 66),
}

# GF(256) 对数表与指数表（本原多项式 0x11D）
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        next_poly = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coef in enumerate(poly):
            next_poly[j] ^= coef
            next_poly[j + 1] ^= _gf_mul(coef, factor)
        poly = next_poly
    return poly


def _rs_encode(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator_poly(ec_len)
    res = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = res[i]
        if coef != 0:
            for j in range(1, len(gen)):
                res[i + j] ^= _gf_mul(gen[j], coef)
    return res[len(data) :]


def _encode_qr_matrix(text: str) -> list[list[bool]]:
    raw = text.encode("utf-8")
    spec = None
    for candidate in _QR_SPECS:
        ver, total_cw, *_ = candidate
        header_bits = 4 + (8 if ver <= 9 else 16)
        if header_bits + len(raw) * 8 <= total_cw * 8:
            spec = candidate
            break
    if spec is None:
        raise ValueError("QR payload exceeds maximum capacity.")

    ver, total_data_cw, ec_cw, g1_blocks, g1_cw, g2_blocks, g2_cw = spec
    bits: list[int] = []

    def push_bits(val: int, length: int) -> None:
        for shift in range(length - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push_bits(0b0100, 4)  # Byte mode
    push_bits(len(raw), 8 if ver <= 9 else 16)
    for b in raw:
        push_bits(b, 8)

    max_bits = total_data_cw * 8
    terminator = min(4, max_bits - len(bits))
    bits.extend([0] * terminator)
    while len(bits) % 8 != 0:
        bits.append(0)

    data_cw: list[int] = []
    for idx in range(0, len(bits), 8):
        byte_val = 0
        for bit in bits[idx : idx + 8]:
            byte_val = (byte_val << 1) | bit
        data_cw.append(byte_val)

    pad_bytes = (0xEC, 0x11)
    pad_idx = 0
    while len(data_cw) < total_data_cw:
        data_cw.append(pad_bytes[pad_idx % 2])
        pad_idx += 1

    blocks_data: list[list[int]] = []
    blocks_ec: list[list[int]] = []
    offset = 0
    for count, cw_len in ((g1_blocks, g1_cw), (g2_blocks, g2_cw)):
        for _ in range(count):
            blk = data_cw[offset : offset + cw_len]
            offset += cw_len
            blocks_data.append(blk)
            blocks_ec.append(_rs_encode(blk, ec_cw))

    final_cw: list[int] = []
    max_data_len = max(len(b) for b in blocks_data)
    for i in range(max_data_len):
        for b in blocks_data:
            if i < len(b):
                final_cw.append(b[i])
    for i in range(ec_cw):
        for ec in blocks_ec:
            final_cw.append(ec[i])

    size = ver * 4 + 17
    matrix: list[list[bool | None]] = [[None] * size for _ in range(size)]
    reserved: list[list[bool]] = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            matrix[r][c] = val
            reserved[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if dr in (-1, 7) or dc in (-1, 7):
                    set_func(r, c, False)
                elif dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4):
                    set_func(r, c, True)
                else:
                    set_func(r, c, False)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    for i in range(8, size - 8):
        set_func(6, i, i % 2 == 0)
        set_func(i, 6, i % 2 == 0)

    set_func(4 * ver + 9, 8, True)

    align = _ALIGNMENT_POSITIONS[ver]
    for ar in align:
        for ac in align:
            if reserved[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = abs(dr) == 2 or abs(dc) == 2 or (dr == 0 and dc == 0)
                    set_func(ar + dr, ac + dc, val)

    # 预留格式信息与版本信息位
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(size - 8, size):
        reserved[8][i] = True
        reserved[i][8] = True

    if ver >= 7:
        for i in range(6):
            for j in range(3):
                reserved[i][size - 11 + j] = True
                reserved[size - 11 + j][i] = True

    # 写入数据位（Mask 0: (r + c) % 2 == 0）
    bit_stream: list[bool] = []
    for cw in final_cw:
        for shift in range(7, -1, -1):
            bit_stream.append(bool((cw >> shift) & 1))

    bit_idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        row_range = range(size - 1, -1, -1) if upward else range(size)
        for r in row_range:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    bit = bit_stream[bit_idx] if bit_idx < len(bit_stream) else False
                    bit_idx += 1
                    matrix[r][c] = bit ^ (((r + c) % 2) == 0)
        upward = not upward
        col -= 2

    # 写入 Format Information (ECC Level L = 01, Mask 0 = 000 -> 5-bit 01000, BCH = 111011111000100)
    fmt_bits = 0b111011111000100
    for i in range(6):
        bit = bool((fmt_bits >> (14 - i)) & 1)
        matrix[8][i] = bit
        matrix[size - 1 - i][8] = bit
    matrix[8][7] = bool((fmt_bits >> 8) & 1)
    matrix[size - 7][8] = bool((fmt_bits >> 8) & 1)
    matrix[8][8] = bool((fmt_bits >> 7) & 1)
    matrix[8][size - 8] = bool((fmt_bits >> 7) & 1)
    matrix[7][8] = bool((fmt_bits >> 6) & 1)
    matrix[8][size - 7] = bool((fmt_bits >> 6) & 1)
    for i in range(6):
        bit = bool((fmt_bits >> (5 - i)) & 1)
        matrix[5 - i][8] = bit
        matrix[8][size - 6 + i] = bit

    # 写入 Version Information (ver >= 7)
    if ver >= 7:
        rem = ver << 12
        gen = 0b1111100100101
        for shift in range(5, -1, -1):
            if rem & (1 << (shift + 12)):
                rem ^= gen << shift
        ver_bits = (ver << 12) | rem
        for idx in range(18):
            bit = bool((ver_bits >> idx) & 1)
            r = idx // 3
            c = size - 11 + (idx % 3)
            matrix[r][c] = bit
            matrix[c][r] = bit

    return [[bool(cell) for cell in row] for row in matrix]


def render_qr_svg(content: str, *, pixel_size: int = 220) -> str:
    """生成内联 SVG 二维码字符串；超出容量时安全回退为提示 SVG。"""
    try:
        modules = _encode_qr_matrix(content)
    except ValueError:
        safe_text = html.escape(content[:60])
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{pixel_size}" height="{pixel_size}" '
            f'viewBox="0 0 {pixel_size} {pixel_size}">'
            f'<rect width="100%" height="100%" fill="#ffffff" stroke="#c8d5ce"/>'
            f'<text x="50%" y="50%" text-anchor="middle" font-size="12" fill="#333333">{safe_text}</text>'
            f"</svg>"
        )

    dim = len(modules)
    quiet = 4
    view_dim = dim + quiet * 2
    rects: list[str] = []
    for r, row in enumerate(modules):
        for c, dark in enumerate(row):
            if dark:
                rects.append(f'<rect x="{c + quiet}" y="{r + quiet}" width="1" height="1"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{pixel_size}" height="{pixel_size}" '
        f'viewBox="0 0 {view_dim} {view_dim}" shape-rendering="crispEdges">'
        f'<rect width="{view_dim}" height="{view_dim}" fill="#ffffff"/>'
        f'<g fill="#111827">{"".join(rects)}</g>'
        f"</svg>"
    )
