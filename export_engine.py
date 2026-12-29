"""Local batch report creation. Never modifies any input or overwrites a destination."""
from pathlib import Path
from copy import copy
from unicodedata import normalize
import tempfile
import os
import re
from collections import Counter
from sor_reader import read_sor


def natural(text):
    return tuple((1, int(x), len(x)) if x.isdecimal() else (0, x.casefold())
                 for x in re.split(r'(\d+)', str(text)))


def collect(folders, recursive=False):
    roots = []
    for entry in folders:
        path = Path(entry).resolve()
        if not path.is_dir():
            raise ValueError(f'找不到文件夹\n{entry}')
        if path not in roots:
            roots.append(path)
    roots.sort(key=lambda p: (natural(p.name),natural(p)))
    names = Counter(p.name.casefold() for p in roots)
    result = []
    seen = set()
    def fail(err):
        raise err
    for root in roots:
        label = root.name or root.drive
        if names[label.casefold()] > 1:
            label = str(root)
        for parent, subdirs, files in os.walk(root, onerror=fail):
            subdirs[:] = sorted((s for s in subdirs if not (Path(parent) / s).is_junction()
                                 and not (Path(parent) / s).is_symlink()), key=natural) if recursive else []
            group = label
            if Path(parent) != root:
                group += ' / ' + Path(parent).relative_to(root).as_posix()
            for filename in sorted(files,key=natural):
                if not filename.lower().endswith('.sor'):
                    continue
                path = Path(parent) / filename
                if path not in seen:
                    seen.add(path)
                    result.append((group,path))
    return result


def group_label(path):
    return path.stem.split('_',1)[0] if '_' in path.stem else '其他记录'


def load(path):
    try:
        r = read_sor(path)
        if not r.get('db') or not r.get('resolution_m') or r['resolution_m'] <= 0:
            raise ValueError('没有可读取的曲线数据')
        return r
    except Exception as exc:
        raise ValueError(f'无法解析以下文件，已停止导出。\n{path}\n{exc}') from exc


def read_pdf_text(page, locate):
    """Skip only the very long line paths on a disposable copy of a direct report."""
    from pypdf.generic import DecodedStreamObject, NameObject
    stream = page.get_contents()
    if stream is None:
        return ''
    data = stream.get_data()
    if data.startswith(b'1 0 0 1 0 0 cm  BT /F1 ') and b'(OTDR  / ' in data[:500]:
        probe = copy(page)
        text_stream = DecodedStreamObject()
        text_stream.set_data(b'\n'.join(
            line for line in data.split(b'\n')
            if not (len(line)>512 and line.startswith(b'n ') and
                    re.fullmatch(rb'n [0-9.\- ]+m [0-9.\- l]+l',line))))
        probe[NameObject('/Contents')] = text_stream
        page = probe
    return page.extract_text(visitor_text=locate) or ''


def find_name(text, number):
    """Both the labelled toolbox field and the standalone report title are valid."""
    text=normalize('NFKC',text)
    named=re.search(r'文\s*件\s*名\s*(?:称)?[\s:]*([^\r\n]*?\.sor)(?![A-Za-z0-9])', text, re.I)
    if named:
        return named.group(1).strip()
    titles=[line.strip() for line in text.splitlines()
            if re.fullmatch(r'.+\.sor',line.strip(),re.I)]
    if len(titles)==1:
        return titles[0]
    if len(titles)>1:
        raise ValueError(f'第 {number} 页含多个 SOR 文件名，无法唯一对应。请使用一页一条记录的 PDF。')
    if not text.strip():
        raise ValueError(f'第 {number} 页没有可提取的文字，请使用从工具箱或本工具直接导出的 PDF。')
    raise ValueError(f'第 {number} 页未找到完整的 .sor 文件名。请选择每页一条记录、带有原文件名的 PDF。')


def name_key(name):
    return normalize('NFKC',name).strip().casefold()


def match_metadata(text, record, number, name):
    # A file name may itself contain a wavelength and pulse width. Compare
    # measurements with the actual fields instead of matching the title.
    flat = re.sub(r'\s+', '', normalize('NFKC',text))
    stamp=record.get('timestamp')
    if not stamp or stamp.replace(' ','') not in flat:
        raise ValueError(f'第 {number} 页的测试时间与 SOR 不一致或缺失。\n{name}\nSOR 时间为 {stamp or "未记录"}')
    for label,field,unit in [('波长','wavelength_nm','nm'),('脉宽','pulse_ns','ns')]:
        found=re.findall(label+r':?(\d+(?:\.\d+)?)'+unit,flat,re.I)
        val=record.get(field)
        if not found or val is None or any(float(v)!=val for v in found):
            detail='、'.join(found) if found else '未识别'
            raise ValueError(f'第 {number} 页的{label}与 SOR 不一致或缺失。\n{name}\nPDF 为 {detail}，SOR 为 {val}，单位为 {unit}。')


def remove_reportlab_footer(page, number, x, y):
    """Direct exports put the page counter at lower right, before the chart."""
    from pypdf.generic import DecodedStreamObject
    data=page.get_contents().get_data()
    # A single drawString on its own line at the verified text position.
    pattern=rb'(?m)^BT 1 0 0 1 ([\d.]+) ([\d.]+) Tm /[\w+]+ [\d.]+ Tf [\d.]+ TL \((?:\\.|[^()\\\r\n])*\) Tj T\* ET[ \t]*\r?$'
    matches=[m for m in re.finditer(pattern,data)
             if abs(float(m[1])-x)<.01 and abs(float(m[2])-y)<.01]
    if len(matches)!=1 or not 0<=y<=55 or not float(page.mediabox.width)*.5<x<float(page.mediabox.width):
        raise ValueError(f'第 {number} 页无法单独定位右下角页码。请取消“隐藏底部页码”后重试。')
    clean=DecodedStreamObject()
    clean.set_data(data[:matches[0].start()]+data[matches[0].end():])
    page.replace_contents(clean.flate_encode())


def remove_footer(page, number, fragments):
    """Remove a standalone final page label only when its text and position agree."""
    from pypdf.generic import DecodedStreamObject
    if not fragments:
        return
    direct = [(x,y) for text,x,y in fragments
              if re.fullmatch(r'(?:续页/)?文件\d+/\d+[·•]?第\d+页',text)]
    if len(direct)==1:
        return remove_reportlab_footer(page, number, *direct[0])
    if len(direct)>1:
        raise ValueError(f'第 {number} 页含有多个页码，无法单独去除。')
    label,x,y = fragments[-1]
    height,width = float(page.mediabox.height),float(page.mediabox.width)
    if not re.fullmatch(r'第\d+页',label):
        if not any(re.fullmatch(r'第\d+页',text) for text,_,_ in fragments):
            return
        raise ValueError(f'第 {number} 页的页码不在独立的末尾文字块中。请取消“隐藏底部页码”后重试。')
    data = page.get_contents().get_data()
    before, bt, end = data.rpartition(b'\nBT')
    # The Windows print driver emits one BT ... ET block, with a single text
    # operation, after all of the drawings. Never clip or cover the table.
    valid = (bt and 0 <= y <= min(60,height*.09) and .25*width <= x <= .75*width
             and re.fullmatch(rb'\s*(?:(?:[\d.+\-]+|/\w+|Tf|Tr|Tc|Tw|Tz|Ts|Tm|Td|TL)\s+)+'
                              rb'(?:\[[\s\d.<>+\-A-Fa-f]*\]\s*TJ|<[A-Fa-f0-9\s]+>\s*Tj)\s+ET(?:\s+Q)*\s*',end))
    if not valid:
        raise ValueError(f'第 {number} 页的页码格式不同，无法单独去除。请取消“隐藏底部页码”后重试。')
    clean = DecodedStreamObject()
    clean.set_data(before+b'\n'+end.rsplit(b'ET',1)[1])
    page.replace_contents(clean.flate_encode())


def add_bookmarks(files, temp, progress, original_pdf, hide_page_numbers=True, metres=True):
    from pypdf import PdfReader, PdfWriter
    if len({p.parent for _,p in files}) != 1:
        raise ValueError('核对原报告时请选择一个直接包含 SOR 文件的文件夹。')
    count = len(files)
    byname = {name_key(p.name):p for _,p in files}
    if len(byname)!=count:
        raise ValueError('存在仅大小写或全角半角不同的文件名，核对时无法唯一对应。')
    compact = {}
    for key in byname:
        compact.setdefault(re.sub(r'\s+', '',key),[]).append(key)
    used = {}
    pdf = PdfReader(original_pdf)
    if pdf.is_encrypted:
        raise ValueError('请选择未加密的工具箱报告。')
    if len(pdf.pages) != count:
        raise ValueError(f'报告共 {len(pdf.pages)} 页，文件夹内有 {count} 个 SOR。\n请选择每页一条曲线且页数一致的报告。')
    out = PdfWriter()
    out.pdf_header = pdf.pdf_header
    out.add_metadata({'/Title':f'{files[0][0]} | OTDR 测试报告（{count} 份）',
                      '/Subject':'光纤测试曲线及事件列表','/Keywords':'OTDR, SOR, '+files[0][0]})
    groups = Counter(group_label(p) for _,p in files)
    parents = {}
    for i,page in enumerate(pdf.pages):
        progress(i,count,f'正在核对报告，第 {i+1} / {count} 页')
        fragments = []
        def locate(text, cm, tm, font, size):
            if text.strip():
                x = tm[4]*cm[0]+tm[5]*cm[2]+cm[4]
                y = tm[4]*cm[1]+tm[5]*cm[3]+cm[5]
                fragments.append((re.sub(r'\s+', '', text),x,y))
        text = read_pdf_text(page, locate if hide_page_numbers else None)
        name = find_name(text,i+1)
        key = name_key(name)
        if key not in byname:
            candidates=compact.get(re.sub(r'\s+', '',key),[])
            if len(candidates)!=1:
                raise ValueError(f'第 {i+1} 页的文件名无法与所选目录中的 SOR 唯一对应。\n{name}')
            key=candidates[0]
        if key in used:
            raise ValueError(f'第 {i+1} 页和第 {used[key]} 页对应同一个文件。\n{name}')
        used[key]=i+1
        path = byname[key]
        r = load(path)
        match_metadata(text,r,i+1,name)
        added = out.add_page(page)
        if hide_page_numbers:
            remove_footer(added, i+1, fragments)
        if metres:
            try:
                if 'SOR 原始记录' in text and 'OTDR' in text:
                    from report_metric import convert_direct
                    convert_direct(added, text)
                else:
                    from vendor_metric import convert_vendor
                    convert_vendor(added, text)
            except (ValueError, KeyError, IndexError) as e:
                raise ValueError(f'第 {i+1} 页未能可靠地换算长度。\n{e}\n如需保留原单位，请取消勾选“长度转为米”。') from e
        g = group_label(path)
        if g not in parents:
            parents[g] = out.add_outline_item(f'{g}   ({groups[g]} 份)',i,is_open=False,bold=True)
        out.add_outline_item(path.stem,i,parent=parents[g])
    out.page_mode = '/UseOutlines'
    progress(count,count,'正在保存书签和原报告页面')
    out.write(temp)
    return dict(files=count,pages=count,warnings=0)


def make_pdf(files, temp, progress, hide_page_numbers=True, metres=True):
    from raw_report import Report
    count = len(files)
    book = Report(temp, files, hide_page_numbers, metres)
    warnings = 0
    for i,(group,path) in enumerate(files,1):
        progress(i-1,count,f'{i} / {count}    {path.name}')
        data = load(path)
        if len(data['events']) < 2:
            warnings += 1
        book.add(data, path, group, group_label(path), i)
    progress(count,count,'正在写入 PDF')
    pages = book.finish()
    return dict(files=count,pages=pages,warnings=warnings)


def export(files, output, progress, original_pdf=None, hide_page_numbers=True, metres=True):
    from pypdf import PdfReader
    if not files:
        raise ValueError('没有找到 .sor 文件。请检查所选文件夹或勾选包含子文件夹。')
    if len(set(p for _,p in files)) != len(files):
        raise ValueError('选择中包含重复的 SOR 文件。')
    target = Path(output).absolute()
    if target.suffix.lower() != '.pdf':
        raise ValueError('保存的文件名必须以 .pdf 结尾。')
    if target.exists():
        raise FileExistsError('该 PDF 已存在，请另选一个文件名，以保留原文件。')
    with tempfile.NamedTemporaryFile(prefix='otdr_',suffix='.tmp',dir=target.parent,delete=False) as f:
        tmp = Path(f.name)
    try:
        if original_pdf:
            result = add_bookmarks(files,tmp,progress,original_pdf,hide_page_numbers,metres)
        else:
            result = make_pdf(files,tmp,progress,hide_page_numbers,metres)
        progress(len(files),len(files),'正在检查 PDF 页数和书签')
        check = PdfReader(tmp)
        if len(check.pages) != result['pages']:
            raise ValueError('写入后页数校验失败，请重新导出。')
        def leaves(items):
            for index,item in enumerate(items):
                if isinstance(item,list):
                    yield from leaves(item)
                elif index + 1 == len(items) or not isinstance(items[index + 1],list):
                    yield item
        bookmarks = list(leaves(check.outline))
        if Counter(it.title for it in bookmarks)!=Counter(p.stem for _,p in files):
            raise ValueError('PDF 书签与源文件不一致，导出已停止。')
        if any(check.get_destination_page_number(it) is None for it in bookmarks):
            raise ValueError('PDF 书签页码校验失败。')
        check.close()
        if os.name=='nt':
            tmp.rename(target)
        else:
            os.link(tmp,target)
        return result
    finally:
        tmp.unlink(missing_ok=True)
