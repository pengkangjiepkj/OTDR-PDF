"""Change only printed distances on the original ReportLab SOR sheets."""
from decimal import Decimal
import re
from pypdf.generic import DecodedStreamObject


_LABEL = re.compile(
    rb'^BT 1 0 0 1 (?P<x>[\d.]+) (?P<y>[\d.]+) Tm (?P<font>/[\w+]+) '
    rb'(?P<size>[\d.]+) Tf [\d.]+ TL \((?P<label>(?:\\.|[^()\\\r\n])*)\) Tj T\* ET[ \t]*\r?$'
)


def _metres(value, places):
    number=Decimal(value.decode('ascii')) * 1000
    return format(number,f'.{places}f').encode('ascii')


def convert_direct(page, text):
    """Convert v1/v2 sheets in place, leaving the path, sequence and analysis intact."""
    flat=re.sub(r'\s+','',text)
    if '距离以m计' in flat and not re.search(r'\d+\.\d+km',flat):
        return False
    if '距离以km计' not in flat or '区段长度' not in flat:
        raise ValueError('未识别事件表中的距离单位。')
    contents=page.get_contents().get_data()
    fonts=page['/Resources']['/Font']
    height=float(page.mediabox.height)
    lines=contents.split(b'\n')
    expected_length=bool(re.search(r'(?:事件跨度|链路长度)\d+\.\d{4}km',flat))
    legend=None
    length=span=positions=sections=0
    headers=[]
    for i,line in enumerate(lines):
        if not line.startswith(b'BT 1 0 0 1 '):
            continue
        match=_LABEL.fullmatch(line)
        if not match:
            continue
        old=match['label']
        size=float(match['size'])
        x=float(match['x'])
        top=height-float(match['y'])
        def width(value):
            face=fonts[match['font'].decode('ascii')]
            widths=face['/Widths']
            first=int(face['/FirstChar'])
            return sum(float(widths[c-first]) for c in value)*size/1000
        if abs(top-150)<.02 and abs(x-50)<.02 and re.fullmatch(rb'\d+\.\d{4} km',old):
            new=_metres(old[:-3],1)+b' m'
            length+=1
        elif abs(top-185)<.02 and re.fullmatch(rb'\d+\.\d{2} km',old):
            new=_metres(old[:-3],0)+b' m'
            x+=width(old)-width(new)
            span+=1
        elif b' km ' in old and b' dB ' in old and abs(size-8.4)<.01:
            if legend is not None:
                raise ValueError('识别到多张事件表。')
            legend=top
            new=old.replace(b' km ',b' m ')
            x+=width(b'k')
        elif legend is not None and abs(top-legend-22.5)<.02 and (150<x<170 or 310<x<330):
            # Table header cells, right aligned at 175 and 353 pt.
            headers.append(1 if x<200 else 2)
            new=old+rb' \(m\)'
            x-=width(b' (m)')
        elif (legend is not None and top>=legend+41.9 and abs(size-8.4)<.01
              and re.fullmatch(rb'\d+\.\d{4}',old)):
            right=x+width(old)
            if abs(right-175)<.05:
                positions+=1
            elif abs(right-353)<.05:
                sections+=1
            else:
                raise ValueError('无法确认事件距离所在的列。')
            new=_metres(old,1)
            x=right-width(new)
        else:
            continue
        lines[i]=(line[:match.start('x')]+f'{x:.4f}'.encode()+
                  line[match.end('x'):match.start('label')]+new+line[match.end('label'):])
    # A first event has a position but no preceding section. Do not accept
    # partial changes or a newly relabelled table with unconverted values.
    tail=text.split('累计损耗')[-1]
    numeric_count=len(re.findall(r'(?m)^\s*\d+\.\d{4}\s*$',tail))
    if not (length==int(expected_length) and span==1 and legend is not None
            and headers==[1,2] and sections==max(0,positions-1)
            and positions+sections==numeric_count and (positions or '未记录事件' in text)):
        raise ValueError('长度、量程或事件距离的数量与表格不一致。')
    converted=DecodedStreamObject()
    converted.set_data(b'\n'.join(lines))
    page.replace_contents(converted.flate_encode())
    return True
