"""Length conversion for the single-curve Windows OTDR print template."""
import re
from decimal import Decimal
from pypdf.generic import DecodedStreamObject


_BLOCK = re.compile(
    rb'BT\s+0 Tr\s+(/\w+) ([\d.]+) Tf\s+1 0 0\.0+ -1 ([\d.]+) ([\d.]+) Tm\s+'
    rb'\[([0-9A-Fa-f<>. +\-]+)\] TJ\s+ET')
_COLUMNS = re.compile(rb'(-\d{4,}\.\d+)')
_HEADER = '序号事件类型位置km损耗dB反射率dB与前点距离km两点损耗dB衰减系数dB/km累计dB'


def _font(font):
    if font.get('/Encoding') != '/Identity-H':
        raise ValueError('该报告字体编码与工具箱打印模板不同。')
    cmap = font['/ToUnicode'].get_data()
    chars = {g.upper(): chr(int(u, 16)) for g, u in re.findall(
        rb'<([0-9A-Fa-f]{4})>\s+<([0-9A-Fa-f]{4})>', cmap)}
    codes = {u: g for g, u in chars.items()}
    w = font['/DescendantFonts'][0].get_object()['/W']
    if len(w) % 3 or any(a != b for a, b in zip(w[::3], w[1::3])):
        raise ValueError('无法核对原报告中的字符宽度。')
    widths = {int(g): int(v) for g, v in zip(w[::3], w[2::3])}
    return chars, codes, widths


def convert_vendor(page, text):
    """Replace distances in the original text stream, preserving the other columns."""
    flat = re.sub(r'\s+', '', text)
    if not re.search(r'(?<!/)km', flat, re.I):
        return False
    if _HEADER not in flat or len(re.findall(r'(?<!/)km', flat, re.I)) != 4:
        raise ValueError('未能确认单曲线报告中的四个距离单位。')

    fonts = {}
    headers = {'位置km': '位置m', '与前点距离km': '与前点距离m'}
    counts = []
    rows, positions, sections = [], [], []

    def rewrite(match):
        name = match[1].decode('ascii')
        size, x, y = map(float, match.group(2, 3, 4))
        summary = abs(x - 126.56) < 1 and (abs(y - 268) < 1 or abs(y - 363) < 1)
        if not summary and not 748 < y < 1050:
            return match[0]
        if name not in fonts:
            fonts[name] = _font(page['/Resources']['/Font'][name])
        chars, codes, widths = fonts[name]
        # This driver often puts an entire row into a single TJ array.
        # Column gaps are at least 1000 font units; letter spacing is smaller.
        parts = _COLUMNS.split(match[5])
        for i in range(0, len(parts), 2):
            cell = parts[i]
            glyphs = re.findall(rb'<([0-9A-Fa-f]{4})>', cell)
            label = ''.join(chars[g.upper()] for g in glyphs)
            width = sum(widths[int(g, 16)] for g in glyphs)
            advance = width - sum(map(float, re.findall(rb'[+-]?\d+\.\d+', cell)))
            center = x + advance * size / 2000
            x += (advance - (float(parts[i+1]) if i+1 < len(parts) else 0)) * size / 1000
            if summary:
                key, places = ('光缆长度', 4) if y < 300 else ('量程', 2)
                if not re.fullmatch(r'\d+\.\d{%d} km' % places, label) or (
                        key + '：' + label.replace(' ', '') not in flat):
                    raise ValueError(f'无法核对{key}的原始数值。')
                value = Decimal(label.split()[0]) * 1000
                new = f'{value:.1f} m' if places == 4 else f'{value:.0f} m'
                counts.append(key)
            elif y < 755 and label in headers:
                new = headers[label]
                counts.append(label)
            elif y > 760 and abs(center - 68) < 3 and label.isdigit():
                rows.append((int(label), round(y)))
                continue
            elif y > 760 and (abs(center - 192) < 3 or abs(center - 410) < 3):
                if not re.fullmatch(r'-?\d+\.\d{4}', label):
                    raise ValueError('事件表中的距离精度与工具箱模板不同。')
                new = f'{Decimal(label) * 1000:.1f}'
                (positions if center < 300 else sections).append(round(y))
            else:
                continue

            # Use the existing embedded glyphs. Split the width difference
            # between adjoining gaps so all subsequent text stays in place.
            encoded = [codes[c] for c in new]
            parts[i] = b'<' + b''.join(encoded) + b'>'
            shift = (sum(widths[int(g, 16)] for g in encoded) - advance) / 2
            if not summary:
                if i:
                    parts[i-1] = b'%.6f' % (float(parts[i-1]) + shift)
                else:
                    parts[i] = (b'%.6f' % shift) + parts[i]
                if i+1 < len(parts):
                    parts[i+1] = b'%.6f' % (float(parts[i+1]) + shift)
        return match[0].replace(match[5], b''.join(parts), 1)

    data = page.get_contents().get_data()
    try:
        converted = _BLOCK.sub(rewrite, data)
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError('未能核对原报告中文字的编码和位置。') from exc
    if counts != ['光缆长度', '量程', '位置km', '与前点距离km']:
        raise ValueError('未能定位原报告中的全部距离字段。')
    if (not rows or rows != list(enumerate(positions, 1)) or sections != positions[1:]
            or len(re.findall(r'(?<![\d.])\d+\.\d{4}(?!\d)', text.split('累计dB')[-1]))
            != len(positions) + len(sections)):
        raise ValueError('事件表中的位置和与前点距离未能逐行对应。')
    stream = DecodedStreamObject()
    stream.set_data(converted)
    page.replace_contents(stream.flate_encode())
    return True
