"""Parse one AWOS clipboard snapshot. Keep the source untouched."""
import re
import unicodedata
from datetime import datetime

END = r"[0-9]{2}[LRC]?"
FIELDS = {
    "2分钟平均风(mps)": "wind_2min",
    "阵风(mps)": "gust",
    "气象光学视程(m)": "optical_range_m",
    "跑道视程(m)": "runway_visual_range_m",
    "修正海压(hPa)": "qnh_hpa",
    "云底高(m)": "cloud_base_m",
    "相对湿度(%)": "humidity_pct",
    "温度(°C)": "temperature_c",
    "1分钟降雨量": "rain_1min",
    "24小时降雨量": "rain_24h",
}


def value(text):
    if text == "///":
        return None
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", text):
        return float(text)
    wind = re.fullmatch(r"(\d+(?:\.\d+)?)/(\d+)°", text)
    if wind:
        return {"speed_mps": float(wind[1]), "direction_deg": int(wind[2])}
    return text  # P2000 and other qualified values are not exact numbers.


def parse(raw):
    text = unicodedata.normalize("NFKC", raw).replace("−", "-")
    lines = [line.strip().rstrip("\\").strip() for line in text.splitlines() if line.strip()]
    if not lines or not re.fullmatch("[A-Z]{4}", lines[0]):
        raise ValueError("缺少机场代码")
    head = next((i for i, line in enumerate(lines) if line.startswith("观测要素")), None)
    if head is None:
        raise ValueError("缺少观测表")
    columns = lines[head].split()[1:]
    if not re.fullmatch(fr"{END} MID {END}", " ".join(columns)) or len(set(columns)) != 3:
        raise ValueError("测点表头不完整")
    prefix = "".join(lines[1:head]).replace(" ", "")
    tabs, marker, details = prefix.partition("最新资料时次:")
    labels = re.findall(fr"{END}/{END}", tabs)
    if not marker or not labels or "".join(labels) != tabs or len(set(labels)) != len(labels):
        raise ValueError("跑道标签或时次不完整")
    matches = [r for r in labels if set(r.split("/")) == {columns[0], columns[2]}]
    if len(matches) != 1:
        raise ValueError("表头与跑道不匹配")
    stamp, utc, gauges = details.partition("(UTC)")
    if not utc:
        raise ValueError("缺少 UTC 标记")
    observed = datetime.strptime(stamp, "%Y-%m-%d%H:%M:%S").isoformat() + "Z"
    stations = {name: {} for name in columns}
    seen = set()
    for line in lines[head+1:]:
        cells = line.split()
        if len(cells) != 4 or cells[0] in seen:
            raise ValueError("表格缺列或重复行")
        seen.add(cells[0])
        field = FIELDS.get(cells[0], "extra:" + cells[0])
        for station, cell in zip(columns, cells[1:]):
            v = value(cell)
            if field == "temperature_c" and v is not None and not isinstance(v, float):
                raise ValueError("温度格式异常")
            stations[station][field] = v
    if not seen.issuperset(FIELDS):
        raise ValueError("观测表缺行")
    for end, reading in re.findall(fr"({END})/M10\(mps\)(///|\d+(?:\.\d+)?/\d+°)", gauges):
        if end not in stations:
            raise ValueError("风表与测点不匹配")
        stations[end]["wind_m10"] = value(reading)
    return dict(icao=lines[0], runway=matches[0], runway_tabs=labels,
                observed_at=observed, stations=stations, raw=raw)
