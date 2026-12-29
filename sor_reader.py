"""Offline SOR v2 reader for single-pulse OTDR traces, Python 3.8+.

Uses original samples and stored KeyEvents. It does not run vendor software or
search the trace for additional events. Distance units are km unless noted.
Basic block reference: https://otdrmaster.github.io/sor-format/docs/sor-format.html
"""
from binascii import crc_hqx
from datetime import datetime, timedelta, timezone
from pathlib import Path
from struct import calcsize, unpack_from


class SorError(ValueError):
    """The record is incomplete, inconsistent, or uses an unsupported format."""


class _Cursor:
    def __init__(self, data, name):
        self.data, self.name, self.pos = data, name, 0

    def get(self, fmt):
        size = calcsize("<" + fmt)
        if self.pos + size > len(self.data):
            raise SorError(self.name + " 数据不完整")
        values = unpack_from("<" + fmt, self.data, self.pos)
        self.pos += size
        return values

    def string(self):
        end = self.data.find(b"\0", self.pos)
        if end == -1:
            raise SorError(self.name + " 缺少字符串结束符")
        raw = self.data[self.pos:end]
        self.pos = end + 1
        try:
            return raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            return raw.decode("gb18030", "replace").strip()


def _blocks(data):
    if not data.startswith(b"Map\0"):
        raise SorError("不支持此文件格式，需要 SOR 2.x 的 Map 头")
    index = _Cursor(data, "Map")
    index.pos = 4
    rev, offset, count = index.get("HIH")
    if not 200 <= rev < 300 or not 12 <= offset <= len(data) or count < 3:
        raise SorError("SOR 版本或目录长度异常")
    index.data = data[:offset]
    blocks = {}
    for _ in range(count - 1):
        key = index.string()
        revision, size = index.get("HI")
        end = offset + size
        if end > len(data):
            raise SorError(key + " 数据不完整")
        if key in ("FxdParams", "DataPts", "KeyEvents", "SupParams", "GenParams", "Cksum"):
            if not 200 <= revision < 300:
                raise SorError(key + " 数据块不是 SOR 2.x")
            head = key.encode("ascii") + b"\0"
            if key in blocks or not data.startswith(head, offset, end):
                raise SorError(key + " 数据块重复或标识错误")
            blocks[key] = _Cursor(data[offset + len(head):end], key)
        offset = end
    if offset != len(data):
        raise SorError("SOR 目录与实际文件大小不符")
    for required in ("FxdParams", "DataPts"):
        if required not in blocks:
            raise SorError("缺少 " + required + " 数据块")
    return rev, blocks


def _labels(blocks):
    g = blocks.get("GenParams")
    cable = fiber = start = finish = operator = nominal = kind = None
    if g:
        g.get("2s")
        cable, fiber = g.string(), g.string()
        kind, nominal = g.get("HH")
        start, finish = g.string(), g.string()
        g.string()  # cable code
        g.get("2sii")
        operator = g.string()
    s = blocks.get("SupParams")
    supplier, main, main_serial, module, serial, software = (
        [s.string() for _ in range(6)] if s else [None] * 6
    )
    if kind in (652, 653, 654, 655, 656, 657):
        fiber_type = "单模 G." + str(kind)
    elif kind == 651:
        fiber_type = "多模 G.651"
    else:
        fiber_type = str(kind) if kind else None
    return dict(cable_id=cable or None, fiber_id=fiber or None,
                location_a=start or None, location_b=finish or None,
                operator=operator or None, fiber_type=fiber_type,
                supplier=supplier or None, model=main or module or None,
                serial=main_serial or serial or None, software=software or None,
                nominal_nm=nominal or None)


def _points(block, expected):
    count, groups = block.get("IH")
    if count != expected or not count or not groups:
        raise SorError("采样点数为空或与测试参数不符")
    levels = []
    for _ in range(groups):
        n, scale = block.get("IH")
        if not n or n > count - len(levels) or not scale or n * 2 > len(block.data) - block.pos:
            raise SorError("采样数据长度或比例异常")
        raw = block.get(str(n) + "H")
        levels.extend(v * scale for v in raw)
    if len(levels) != count:
        raise SorError("采样数据不完整")
    # The dB axis is relative. Set the lowest sample to zero.
    floor = max(levels)
    return [(floor - v) / 1000000 for v in levels]


def _events(block, sec_to_km, spacing, t3):
    events, joins = [], []
    length = total = average = orl = origin = None
    cumulative = 0.0
    raw_summary = length_source = None
    if block is not None:
        count, = block.get("H")
        for _ in range(count):
            number, ticks, slope, loss, reflection, code = block.get("HIhhi6s")
            block.get("2s5I")
            block.string()
            code = code.decode("ascii", "replace").strip("\0 ")
            kind = {"0": "接续", "1": "反射", "2": "饱和反射"}.get(code[:1], "其他")
            # T3Lab writes sample positions rounded to 100 ps. Snap them back
            # to integer samples before subtracting or rounding the distances.
            sample = round(ticks * 10000 / spacing)
            sample_ticks = sample * spacing / 10000
            exact_ticks = sample_ticks if t3 and abs(sample_ticks - ticks) <= 1 else ticks
            km = exact_ticks * sec_to_km * 1e-10
            loss /= 1000
            if code.startswith("0"):
                joins.append(loss)
            section = section_loss = coeff = acc = None
            if events:
                section = km - events[-1]["km"]
                if section < 0:
                    raise SorError("事件位置顺序异常")
                coeff = slope / 1000
                section_loss = section * coeff
                cumulative += section_loss + loss
                acc = cumulative
            events.append(dict(number=number, type=kind, code=code, km=km,
                               ticks_100ps=ticks, raw_km=ticks * sec_to_km * 1e-10,
                               loss_db=loss, reflectance_db=reflection / 1000 if reflection else None,
                               section_km=section, section_loss_db=section_loss,
                               slope_db_km=coeff, cumulative_db=acc))
        raw_summary = block.get("iIIHII")
        end_loss, a, b, ret, _, _ = raw_summary
        if ret not in (0, 65535):
            orl = ret / 1000
        if b > a:
            length = (b - a) * sec_to_km * 1e-10
            length_source = "KeyEvents"
        elif len(events) >= 2:
            length = events[-1]["km"] - events[0]["km"] or None
            length_source = "events" if length else None
        if end_loss or b > a:
            total, origin = end_loss / 1000, "KeyEvents"
        elif length and len(events) >= 2:
            # A zero-filled trailer is common with T3Lab. Sum the lead-in
            # sections and intermediate event losses, excluding both end faces.
            total = (sum(e["section_loss_db"] for e in events[1:])
                     + sum(e["loss_db"] for e in events[1:-1]))
            origin = "sections"
        if length and total is not None:
            average = total / length
    return dict(events=events, length_km=length, length_source=length_source,
                raw_summary=raw_summary, total_loss_db=total,
                avg_loss_db_km=average, orl_db=orl, loss_source=origin,
                avg_splice_loss_db=sum(joins) / len(joins) if joins else None,
                max_splice_loss_db=max(joins) if joins else None)


def read_sor(path):
    """Return a flat measurement dict with numeric fields and a list of events.

    Samples are relative dB at start_km + i * resolution_m / 1000. The timestamp
    is UTC+08:00. Missing values are None. loss_source='sections' flags a loss
    derived from the stored event table. raw_summary preserves the six numeric
    fields of the KeyEvents trailer in their original order and units. Event
    raw_km comes from the stored 100 ps ticks, before sample-grid adjustment.
    No new events are inferred.
    """
    path = Path(path)
    data = path.read_bytes()
    revision, blocks = _blocks(data)
    result = _labels(blocks)
    t3 = (result["supplier"] or "").casefold() == "t3lab"
    if "Cksum" in blocks:
        stored, = blocks["Cksum"].get("H")
        if t3 and (data[-8:-2] != b"Cksum\0" or stored != crc_hqx(data[:-2], 0xFFFF)):
            raise SorError("文件校验失败，请检查 SOR 原件")
    f = blocks["FxdParams"]
    stamp, unit, wave, offset, _, npulse = f.get("I2sHiiH")
    if npulse != 1:
        raise SorError("仅支持单一脉宽的 SOR 记录")
    pulse, spacing, n, index, backscatter, _, duration = f.get("HIIIHIH")
    span, direct_range, panel = f.get("Iii")
    _, _, _, loss, reflection, end = f.get("HhHHHH")
    trace_type, = f.get("2s")
    if offset or panel or trace_type not in (b"ST", b"RT", b"RF"):
        raise SorError("暂不支持有采集偏移或非普通测量曲线的 SOR 文件")
    if not spacing or not 100000 <= index <= 300000:
        raise SorError("采样间隔或折射率异常")
    ior = index / 100000
    sec_to_km = 299792.458 / ior
    resolution_m = sec_to_km * spacing * 1e-11
    span_km = span * sec_to_km * 1e-10 or n * resolution_m / 1000
    # The local T3Lab firmware uses seconds and whole metres in these fields.
    if t3 and unit == b"mt" and direct_range > 0:
        span_km = direct_range / 1000
    stamp_text = (datetime.fromtimestamp(stamp, timezone(timedelta(hours=8)))
                  .strftime("%Y-%m-%d %H:%M:%S")) if stamp else None
    result.update(name=path.name, timestamp=stamp_text, ior=ior, version=revision / 100,
                  wavelength_nm=wave / 10 if wave else result["nominal_nm"],
                  pulse_ns=pulse, duration_s=(duration if t3 else duration / 10) or None,
                  range_km=span_km, resolution_m=resolution_m,
                  start_km=offset * sec_to_km * 1e-10,
                  backscatter_db=-backscatter / 10, loss_threshold_db=loss / 1000,
                  reflection_threshold_db=-reflection / 1000, end_threshold_db=end / 1000,
                  db=_points(blocks["DataPts"], n))
    result.update(_events(blocks.get("KeyEvents"), sec_to_km, spacing, t3))
    return result
