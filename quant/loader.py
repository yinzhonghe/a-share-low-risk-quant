# -*- coding: utf-8 -*-
"""
loader.py — 华泰专业版本地数据读取（hd1.0 格式）

已验证结构（history\\shase\\day\\*.day、min\\*.min、min5\\*.mn5 通用）:
  0x00  magic  "hd1.0"
  0x06  uint32 槽位数
  0x0A  uint16 数据区偏移 dataoff
  0x0E  uint16 字段数 nfields   -> 记录体长度 = nfields * 4
  记录体: 每字段 4 字节 = 3 字节小端尾数 + 1 字节类型标签
    tag 0xC0 -> 价格, 尾数/10000
    tag 0xC2 -> 指数点位, 尾数/1000
    tag 0xFF -> 空值
    tag 0x00 -> 整数(成交量/金额等)
  日线记录首字段 = 日期 int(YYYYMMDD)
  分钟记录首字段 = 时间打包整数（尚未完全解出，见 read_min 注释）

对外主要接口:
  read_day(path)            -> list[Bar]
  read_min(path)            -> list[dict]   (原始记录，时间字段原样保留)
  load_day_panel(dir, ...)  -> {code: [Bar]}
  load_csv_bars(path)       -> list[Bar]    (复用 export_sh_day.py 产出的 CSV)
"""
import os
import struct
import csv

MAGIC = b"hd1.0"

PRICE_TAGS = {0xC0: 1e4, 0xC1: 1e5, 0xC2: 1e3, 0xC3: 1e6}


class Bar(object):
    __slots__ = ("date", "open", "high", "low", "close", "volume", "amount", "raw")

    def __init__(self, date, open_, high, low, close, volume=0.0, amount=0.0, raw=None):
        self.date = date
        self.open = open_
        self.high = high
        self.low = low
        self.close = close
        self.volume = volume
        self.amount = amount
        self.raw = raw or []

    def __repr__(self):
        return "<Bar %s O%.2f H%.2f L%.2f C%.2f V%.0f>" % (
            self.date, self.open, self.high, self.low, self.close, self.volume)


def _decode_field(buf, off):
    """3 字节小端尾数 + 1 字节 tag -> (value, tag)"""
    m = buf[off] | (buf[off + 1] << 8) | (buf[off + 2] << 16)
    tag = buf[off + 3]
    if tag == 0xFF:
        return None, tag
    if tag in PRICE_TAGS:
        return m / PRICE_TAGS[tag], tag
    if tag == 0x00:
        return float(m), tag
    return None, tag               # 未知 tag 不猜，返回空


def read_header(path):
    with open(path, "rb") as f:
        head = f.read(0x40)
    if head[:5] != MAGIC:
        raise ValueError("不是 hd1.0 文件: %s (magic=%r)" % (path, head[:5]))
    slots = struct.unpack_from("<I", head, 0x06)[0]
    dataoff = struct.unpack_from("<H", head, 0x0A)[0]
    nfields = struct.unpack_from("<H", head, 0x0E)[0]
    return {"slots": slots, "dataoff": dataoff, "nfields": nfields,
            "rec_size": nfields * 4}


def read_day(path):
    """读日线，返回按日期升序的 Bar 列表"""
    meta = read_header(path)
    rs, off0, nf = meta["rec_size"], meta["dataoff"], meta["nfields"]
    size = os.path.getsize(path)
    bars = []
    with open(path, "rb") as f:
        f.seek(off0)
        buf = f.read()
    # 注意: 头部 0x06 的 slots 是数据块数, 不等于记录数, 记录数以 (文件大小-数据区偏移) 为准
    n = (len(buf) // rs) if rs else 0
    for i in range(n):
        base = i * rs
        if base + rs > len(buf):
            break
        date = struct.unpack_from("<I", buf, base)[0]
        if date < 19000101 or date > 29991231:
            continue
        # 只要求 O/H/L/C 四个字段有效，其余字段（部分为 FFFFFFFF）允许缺失
        vals = []
        for k in range(1, min(nf, 5)):
            v, _tag = _decode_field(buf, base + k * 4)
            if v is None:
                vals = []
                break
            vals.append(v)
        if len(vals) < 4:
            continue
        o, h, l, c = vals[0], vals[1], vals[2], vals[3]
        vol = amt = 0.0
        if nf > 5:
            v, _t = _decode_field(buf, base + 5 * 4)
            vol = v if v is not None else 0.0
        if nf > 6:
            v, _t = _decode_field(buf, base + 6 * 4)
            amt = v if v is not None else 0.0
        bars.append(Bar(date, o, h, l, c, vol, amt, vals))
    bars.sort(key=lambda b: b.date)
    return bars


def read_min(path):
    """
    读分钟线。首字段为打包时间整数，目前只做结构解析，时间语义留待确认：
    已知 600000.min 末根收盘 10.55 与 11-27 日线收盘一致；
    首字段相邻差多为 1，日界跳变 1694，午间出现 5 的跳变。
    兜底方案：按“每交易日 241 根 + 交易日历回推”赋日期。
    """
    meta = read_header(path)
    rs, off0, nf = meta["rec_size"], meta["dataoff"], meta["nfields"]
    size = os.path.getsize(path)
    rows = []
    with open(path, "rb") as f:
        f.seek(off0)
        buf = f.read()
    n = (len(buf) // rs) if rs else 0
    for i in range(n):
        base = i * rs
        if base + rs > len(buf):
            break
        seq = struct.unpack_from("<I", buf, base)[0]
        if seq == 0 or seq == 0xFFFFFFFF:
            continue
        vals = []
        for k in range(1, nf):
            v, _tag = _decode_field(buf, base + k * 4)
            vals.append(v)
        if len(vals) < 4 or vals[0] is None:
            continue
        rows.append({"seq": seq, "open": vals[0], "high": vals[1],
                     "low": vals[2], "close": vals[3],
                     "volume": vals[4] if len(vals) > 4 else 0.0,
                     "values": vals})
    return meta, rows


def load_day_panel(day_dir, codes=None, limit=None):
    """批量读取目录内日线 -> {code: [Bar]}"""
    files = sorted(f for f in os.listdir(day_dir) if f.lower().endswith(".day"))
    if codes:
        files = [f for f in files if f[:-4] in codes]
    if limit:
        files = files[:limit]
    panel = {}
    for f in files:
        try:
            panel[f[:-4]] = read_day(os.path.join(day_dir, f))
        except Exception as e:      # 单文件坏不影响整体
            print("[warn] %s: %s" % (f, e))
    return panel


def load_csv_bars(path, code=None):
    """读 export_sh_day.py 导出的 CSV（兼容中文表头：代码/日期/开盘/最高/最低/收盘/成交量(手)/成交额(万元)）"""
    KEYS = {
        "code": ("code", "代码"),
        "date": ("date", "日期"),
        "open": ("open", "开盘"),
        "high": ("high", "最高"),
        "low": ("low", "最低"),
        "close": ("close", "收盘"),
        "volume": ("volume", "成交量(手)", "成交量"),
        "amount": ("amount", "成交额(万元)", "成交额"),
    }

    def pick(row, field, default=None):
        for k in KEYS[field]:
            if k in row and row[k] not in ("", None):
                return row[k]
        return default

    bars = []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            try:
                if code and str(pick(row, "code", "")) != code:
                    continue
                bars.append(Bar(
                    int(pick(row, "date")), float(pick(row, "open")),
                    float(pick(row, "high")), float(pick(row, "low")),
                    float(pick(row, "close")),
                    float(pick(row, "volume", 0) or 0),
                    float(pick(row, "amount", 0) or 0)))
            except (KeyError, TypeError, ValueError):
                continue
    return bars


def resample_day(bars, freq="W"):
    """日线聚合成周/月线，用于多周期对照"""
    out, key = [], None
    cur = None
    for b in bars:
        if freq == "M":
            k = b.date // 100
        else:
            k = b.date // 100  # 简化：按自然周由调用方再细分
        if k != key:
            if cur:
                out.append(cur)
            cur = Bar(b.date, b.open, b.high, b.low, b.close, 0, 0)
            key = k
        else:
            cur.high = max(cur.high, b.high)
            cur.low = min(cur.low, b.low)
            cur.close = b.close
            cur.date = b.date
    if cur:
        out.append(cur)
    return out
