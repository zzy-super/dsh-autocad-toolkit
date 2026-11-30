"""acad_standards.py - discipline standards and a schematic symbol library.

Data only: the MCP server turns this into AutoLISP. Three disciplines are
covered - mechanical (机械), electrical (电气) and process (工艺/P&ID).

Coordinate conventions
  * everything is millimetres, symbol geometry sits in a small box near the
    origin and is inserted at (x, y) with a scale and rotation;
  * block geometry is drawn on layer "0" so it takes the colour/linetype of the
    layer the INSERT lands on - the usual AutoCAD block discipline;
  * angles are degrees, as DXF wants them.
"""

# ---------------------------------------------------------------- primitives
# ("L", p1, p2) line        ("C", centre, r) circle      ("A", centre, r, a1, a2) arc
# ("P", [pts], closed) polyline  ("D", centre, r) filled dot   ("TX", s, p, h) text


def L(x1, y1, x2, y2):
    return ("L", (x1, y1), (x2, y2))


def C(cx, cy, r):
    return ("C", (cx, cy), r)


def A(cx, cy, r, a1, a2):
    return ("A", (cx, cy), r, a1, a2)


def P(pts, closed=False):
    return ("P", list(pts), closed)


def D(x, y, r=0.45):
    return ("D", (x, y), r)


def TX(s, x, y, h=5.0):
    return ("TX", s, (x, y), h)


# -------------------------------------------------------------------- layers
# (name, colour, linetype, lineweight in 1/100 mm)
LAYERS = {
    "common": [
        ("粗实线", 7, "Continuous", 50),
        ("细实线", 7, "Continuous", 25),
        ("虚线", 6, "HIDDEN", 35),
        ("中心线", 1, "CENTER", 25),
        ("双点画线", 1, "PHANTOM", 25),
        ("尺寸", 4, "Continuous", 25),
        ("文字", 7, "Continuous", 25),
        ("剖面线", 3, "Continuous", 25),
        ("图框", 7, "Continuous", 70),
        ("标题栏", 7, "Continuous", 50),
        ("DEFPOINTS", 7, "Continuous", 13),
    ],
    "mech": [
        ("螺纹", 7, "Continuous", 25),
        ("标准件", 7, "Continuous", 25),
        ("焊接", 7, "Continuous", 25),
        ("基准", 7, "Continuous", 25),
    ],
    "elec": [
        ("主回路", 7, "Continuous", 50),
        ("控制回路", 7, "Continuous", 25),
        ("电气符号", 7, "Continuous", 25),
        ("端子", 7, "Continuous", 25),
        ("接地", 3, "Continuous", 35),
        ("线号", 4, "Continuous", 25),
        ("位号", 4, "Continuous", 25),
    ],
    "process": [
        ("设备", 7, "Continuous", 50),
        ("管道", 7, "Continuous", 50),
        ("管道-辅助", 6, "DASHED", 35),
        ("仪表信号", 1, "DASHED", 25),
        ("仪表", 7, "Continuous", 25),
        ("设备位号", 4, "Continuous", 25),
        ("管号", 4, "Continuous", 25),
        ("阀门", 7, "Continuous", 35),
    ],
}

DEFAULT_LAYERS = {
    "mech": "粗实线",
    "elec": "主回路",
    "process": "设备",
    "common": "细实线",
}

# ------------------------------------------------------------- text / dims
TEXT_STYLES = [
    # name, font, bigfont, width factor
    ("DSH_GB", "gbenor.shx", "gbcbig", 1.0),       # GB 工程字，带中文大字体
    ("DSH_CN", "simsun.ttc", "", 1.0),             # 宋体，用于大段中文
]

# dimension style variables for a GB-like mechanical/schematic look
DIM_VARS = {
    "DIMTXT": 5.0,     # 尺寸数字高（GB/T 14691 字高系列）
    "DIMASZ": 3.0,     # 箭头长度
    "DIMEXE": 1.5,     # 尺寸界线超出尺寸线
    "DIMEXO": 1.0,     # 尺寸界线起点偏移
    "DIMGAP": 1.0,     # 文字与尺寸线间距
    "DIMTAD": 1,       # 文字在尺寸线上方
    "DIMTIH": 1,       # 尺寸界内文字水平
    "DIMTOH": 1,       # 尺寸界外文字水平
    "DIMDEC": 1,       # 小数位数
    "DIMZIN": 8,       # 抑制前导零
    "DIMLFAC": 1.0,
    "DIMCLRD": 4,
    "DIMCLRE": 4,
    "DIMCLRT": 7,
    "DIMBLK": "",
}

# ---------------------------------------------------------------- sheet size
SHEETS = {
    "A0": (1189.0, 841.0),
    "A1": (841.0, 594.0),
    "A2": (594.0, 420.0),
    "A3": (420.0, 297.0),
    "A4": (297.0, 210.0),
}

TITLE_W, TITLE_H = 180.0, 56.0

# lines of the GB-style title block, local coords with origin at its lower left
TITLE_LINES = [
    ((0, 0), (TITLE_W, 0)),
    ((0, TITLE_H), (TITLE_W, TITLE_H)),
    ((0, 0), (0, TITLE_H)),
    ((TITLE_W, 0), (TITLE_W, TITLE_H)),
    ((0, 42), (TITLE_W, 42)),
    ((0, 28), (106, 28)),
    ((0, 14), (TITLE_W, 14)),
    ((14, 0), (14, 42)),
    ((52, 0), (52, 42)),
    ((106, 0), (106, TITLE_H)),
    ((143, 0), (143, 14)),
]

# (field key, label, x, y, w, h, value height)
TITLE_CELLS = [
    ("unit", "单位名称", 0, 42, 106, 14, 5.0),
    ("dwg_no", "图号", 106, 42, 74, 14, 5.0),
    ("designed", "设计", 0, 28, 14, 14, 5.0),
    ("designed_sign", "", 12, 28, 40, 14, 5.0),
    ("designed_date", "", 52, 28, 54, 14, 5.0),
    ("title", "图名", 106, 14, 74, 28, 5.0),
    ("checked", "审核", 0, 14, 14, 14, 5.0),
    ("checked_sign", "", 12, 14, 40, 14, 5.0),
    ("checked_date", "", 52, 14, 54, 14, 5.0),
    ("approved", "批准", 0, 0, 14, 14, 5.0),
    ("approved_sign", "", 12, 0, 40, 14, 5.0),
    ("approved_date", "", 52, 0, 54, 14, 5.0),
    ("scale", "比例", 106, 0, 37, 14, 5.0),
    ("material", "材料", 143, 0, 37, 14, 5.0),
]

# ------------------------------------------------------------------ symbols
# A P&ID valve is the "bowtie": two triangles meeting tip to tip. The two
# vertical bases are what make it read as a valve and not as an arrow - every
# valve below starts from this spine and only adds its operator.
VALVE_BASE = [
    L(-8, 0, -4, 0), L(4, 0, 8, 0),
    L(-4, -2.5, -4, 2.5), L(-4, 2.5, 0, 0), L(-4, -2.5, 0, 0),
    L(0, 0, 4, 2.5), L(0, 0, 4, -2.5), L(4, -2.5, 4, 2.5),
]

# natural sizes are millimetres at 1:1; insert with scale = drawing scale
SYMBOLS = {
    # ------------------------------------------------------------ 机械
    "roughness": {
        "zh": "表面粗糙度", "cat": "mech", "size": 16,
        "prims": [L(0, 0, 3, 5.2), L(3, 5.2, 6, 0), L(6, 0, 16, 0)],
    },
    "roughness_machined": {
        "zh": "表面粗糙度(去除材料)", "cat": "mech", "size": 16,
        "prims": [L(0, 0, 3, 5.2), L(3, 5.2, 6, 0), L(6, 0, 0, 0), L(6, 0, 16, 0),
                  L(6, 0, 6, 5.2)],
    },
    "datum": {
        "zh": "基准符号", "cat": "mech", "size": 8,
        "prims": [P([(0, 0), (6, 0), (3, -4)], True), L(3, 0, 3, 4),
                  P([(0, 4), (6, 4), (6, 10), (0, 10)], True)],
    },
    "weld_fillet": {
        "zh": "角焊缝符号", "cat": "mech", "size": 14,
        "prims": [L(0, 0, 18, 0), L(4, 0, 4, 5), L(4, 0, 8, 5), L(4, 5, 8, 5)],
    },
    "weld_basic": {
        "zh": "焊接基本符号", "cat": "mech", "size": 14,
        "prims": [L(0, 0, 18, 0), L(5, 0, 8, 5), L(8, 5, 11, 0)],
    },
    "center_hole": {
        "zh": "中心孔", "cat": "mech", "size": 8,
        "prims": [L(-4, 0, 4, 0), L(0, 0, 0, 3), L(-1.5, 1.5, 0, 3), L(1.5, 1.5, 0, 3),
                  L(-4, 0, 0, 3), L(4, 0, 0, 3)],
    },
    "thread_ext": {
        "zh": "外螺纹", "cat": "mech", "size": 10,
        "prims": [P([(0, 0), (12, 0), (12, 4), (0, 4)], True),
                  L(0, 4.6, 12, 4.6)],
    },
    "keyway": {
        "zh": "键槽", "cat": "mech", "size": 12,
        "prims": [P([(0, 0), (10, 0), (10, 4), (0, 4)], True), A(5, 0, 2.6, 0, 180)],
    },
    "bearing": {
        "zh": "滚动轴承", "cat": "mech", "size": 12,
        "prims": [P([(0, 0), (10, 0), (10, 6), (0, 6)], True),
                  P([(0, 1.5), (10, 1.5), (10, 4.5), (0, 4.5)], True),
                  L(0, 1.5, 2.6, 4.5), L(3.4, 1.5, 6.0, 4.5), L(6.8, 1.5, 9.4, 4.5)],
    },
    "bolt": {
        "zh": "六角头螺栓", "cat": "mech", "size": 16,
        "prims": [P([(0, -3), (5, -3), (5, 3), (0, 3)], True), L(5, -1.5, 16, -1.5),
                  L(5, 1.5, 16, 1.5), L(0, -3, 0, 3)],
    },
    "section_mark": {
        "zh": "剖切符号", "cat": "mech", "size": 10,
        "prims": [L(0, -4, 0, 4), L(0, 4, -1.8, 1.8), L(0, 4, 1.8, 1.8)],
    },
    "detail_mark": {
        "zh": "局部放大标记", "cat": "mech", "size": 14,
        "prims": [C(0, 0, 5), L(3.5, 3.5, 10, 10), P([(10, 10), (16, 10), (16, 16)])],
    },
    "centerline_cross": {
        "zh": "中心十字线", "cat": "mech", "size": 20,
        "prims": [L(-8, 0, 8, 0), L(0, -8, 0, 8)],
    },

    # ------------------------------------------------------------ 电气
    "res": {
        "zh": "电阻", "cat": "elec", "size": 12,
        "prims": [L(0, 0, 3, 0), P([(3, -2.5), (9, -2.5), (9, 2.5), (3, 2.5)], True),
                  L(9, 0, 12, 0)],
    },
    "cap": {
        "zh": "电容", "cat": "elec", "size": 8,
        "prims": [L(0, 0, 3.5, 0), L(3.5, -3, 3.5, 3), L(4.5, -3, 4.5, 3), L(4.5, 0, 8, 0)],
    },
    "cap_pol": {
        "zh": "极性电容", "cat": "elec", "size": 8,
        "prims": [L(0, 0, 3.5, 0), L(3.5, -3, 3.5, 3), A(5.5, 0, 2, 90, 270),
                  L(5.5, 0, 8, 0), L(1.2, 2.2, 2.6, 2.2), L(1.9, 1.5, 1.9, 2.9)],
    },
    "ind": {
        "zh": "电感", "cat": "elec", "size": 12,
        "prims": [L(0, 0, 2, 0), A(3.5, 0, 1.5, 0, 180), A(5.5, 0, 1.5, 0, 180),
                  A(7.5, 0, 1.5, 0, 180), A(9.5, 0, 1.5, 0, 180), L(11, 0, 13, 0)],
    },
    "diode": {
        "zh": "二极管", "cat": "elec", "size": 10,
        "prims": [L(0, 0, 3, 0), P([(3, -2.5), (7, 0), (3, 2.5)], True),
                  L(7, -2.5, 7, 2.5), L(7, 0, 10, 0)],
    },
    "led": {
        "zh": "发光二极管", "cat": "elec", "size": 12,
        "prims": [L(0, 0, 3, 0), P([(3, -2.5), (7, 0), (3, 2.5)], True),
                  L(7, -2.5, 7, 2.5), L(7, 0, 10, 0),
                  L(8, 4, 10.5, 6.5), L(9.6, 6.5, 10.5, 6.5), L(10.5, 6.5, 10.5, 5.6),
                  L(10, 3, 12.5, 5.5), L(11.6, 5.5, 12.5, 5.5), L(12.5, 5.5, 12.5, 4.6)],
    },
    "npn": {
        "zh": "NPN三极管", "cat": "elec", "size": 12,
        "prims": [C(0, 0, 5), L(-6, 0, -2.5, 0), L(-2.5, -2.5, -2.5, 2.5),
                  L(-2.5, -1.2, 1.2, -3.4), L(-2.5, 1.2, 1.2, 3.4),
                  L(1.2, -3.4, 1.2, -6), L(1.2, 3.4, 1.2, 6),
                  P([(2.6, -4.4), (4.4, -5.2), (2.6, -6.0)], True)],
    },
    "contact_no": {
        "zh": "常开触点", "cat": "elec", "size": 10,
        "prims": [L(-5, 0, -1, 0), L(1, 0, 5, 0),
                  L(-1, 0, 1.4, 2.6), L(1, -0.9, 1, 0.9)],
    },
    "contact_nc": {
        "zh": "常闭触点", "cat": "elec", "size": 10,
        "prims": [L(-5, 0, -1, 0), L(1, 0, 5, 0),
                  L(-1, 0, 1, 0), L(1, -0.9, 1, 0.9), L(-1, -0.9, -1, 0.9)],
    },
    "coil": {
        "zh": "线圈", "cat": "elec", "size": 10,
        "prims": [L(0, 0, 2, 0), P([(2, -2.5), (8, -2.5), (8, 2.5), (2, 2.5)], True),
                  L(8, 0, 10, 0)],
    },
    "breaker": {
        "zh": "断路器", "cat": "elec", "size": 12,
        "prims": [L(-6, 0, -2, 0), L(2, 0, 6, 0), L(-2, 0, 1.6, 2.6),
                  L(0.3, 0.7, 1.5, 1.9), L(1.5, 0.7, 0.3, 1.9)],
    },
    "fuse": {
        "zh": "熔断器", "cat": "elec", "size": 12,
        "prims": [L(0, 0, 2, 0), P([(2, -1.8), (10, -1.8), (10, 1.8), (2, 1.8)], True),
                  L(2, 0, 10, 0), L(10, 0, 12, 0)],
    },
    "thermal": {
        "zh": "热继电器", "cat": "elec", "size": 12,
        "prims": [L(0, 0, 2, 0), P([(2, -1.8), (9, -1.8), (9, 1.8), (2, 1.8)], True),
                  L(2, 0, 6, 0), L(6, 0, 9, 1.8), L(9, 0, 12, 0)],
    },
    "motor": {
        "zh": "电动机", "cat": "elec", "size": 12,
        "prims": [C(0, 0, 5), TX("M", -2.0, -1.8, 4.0)],
    },
    "transformer": {
        "zh": "变压器", "cat": "elec", "size": 12,
        "prims": [A(0, -1.2, 1.6, 300, 60), A(0, -1.2, 2.6, 300, 60),
                  A(0, 1.2, 1.6, 120, 240), A(0, 1.2, 2.6, 120, 240),
                  L(-1.4, -1.2, -1.4, -4), L(1.4, -1.2, 1.4, -4),
                  L(-1.4, 1.2, -1.4, 4), L(1.4, 1.2, 1.4, 4)],
    },
    "ground_pe": {
        "zh": "保护接地", "cat": "elec", "size": 10,
        "prims": [L(0, 0, 0, 2), L(-3.5, 0, 3.5, 0), L(-2.2, -1.6, 2.2, -1.6),
                  L(-1.0, -3.2, 1.0, -3.2)],
    },
    "ground_sig": {
        "zh": "信号地", "cat": "elec", "size": 10,
        "prims": [L(0, 0, 0, 2), P([(-3.5, 0), (0, -3), (3.5, 0)], True)],
    },
    "terminal": {
        "zh": "端子", "cat": "elec", "size": 8,
        "prims": [C(0, 0, 2), L(-4, 0, -2, 0), L(2, 0, 4, 0)],
    },
    "button_no": {
        "zh": "常开按钮", "cat": "elec", "size": 12,
        "prims": [L(-5, 0, -1, 0), L(1, 0, 5, 0), L(-1, 0, 1.4, 2.6),
                  L(1, -0.9, 1, 0.9), L(1.4, 2.6, 1.4, 4.0), L(-0.4, 4.0, 3.2, 4.0)],
    },
    "lamp": {
        "zh": "指示灯", "cat": "elec", "size": 10,
        "prims": [C(0, 0, 5), L(-5, -5, 5, 5), L(-5, 5, 5, -5),
                  L(-8, 0, -5, 0), L(5, 0, 8, 0)],
    },
    "junction": {
        "zh": "连接点", "cat": "elec", "size": 3,
        "prims": [D(0, 0, 1.2)],
    },

    # ------------------------------------------------------------ 工艺 P&ID
    "valve_gate": {
        "zh": "闸阀", "cat": "process", "size": 16,
        "prims": VALVE_BASE + [L(0, 0, 0, 4.5), L(-1.8, 4.5, 1.8, 4.5)],
    },
    "valve_globe": {
        "zh": "截止阀", "cat": "process", "size": 16,
        "prims": VALVE_BASE + [C(0, 0, 1.2), L(0, 1.2, 0, 4.5), L(-1.8, 4.5, 1.8, 4.5)],
    },
    "valve_ball": {
        "zh": "球阀", "cat": "process", "size": 16,
        "prims": VALVE_BASE + [C(0, 0, 1.4), L(0, 1.4, 0, 4.5), L(-1.8, 4.5, 1.8, 4.5)],
    },
    "valve_butterfly": {
        "zh": "蝶阀", "cat": "process", "size": 16,
        "prims": VALVE_BASE + [L(0, -2.5, 0, 2.5), L(0, 2.5, 0, 4.5),
                               L(-1.8, 4.5, 1.8, 4.5)],
    },
    "valve_check": {
        "zh": "止回阀", "cat": "process", "size": 16,
        "prims": VALVE_BASE + [P([(-1.6, -1.6), (1.6, 0), (-1.6, 1.6)], True)],
    },
    "valve_control": {
        "zh": "气动调节阀", "cat": "process", "size": 18,
        "prims": VALVE_BASE + [L(0, 0, 0, 3.0), A(0, 4.5, 1.6, 0, 180),
                               L(-1.6, 3.0, 1.6, 3.0), L(0, 6.1, 0, 8.5)],
    },
    "valve_relief": {
        "zh": "安全阀", "cat": "process", "size": 18,
        "prims": VALVE_BASE + [L(-3.2, 1.2, 3.2, 1.2), L(0, 1.2, 0, 4.5),
                               L(0, 4.5, 0, 8.0), L(0, 8.0, 3.5, 8.0)],
    },
    "pump_centrifugal": {
        "zh": "离心泵", "cat": "process", "size": 14,
        "prims": [C(0, 0, 6), L(-9, 0, -6, 0), L(0, 6, 0, 10),
                  P([(-2.5, -1.8), (3.2, 0), (-2.5, 1.8)], True)],
    },
    "pump_recip": {
        "zh": "往复泵", "cat": "process", "size": 14,
        "prims": [C(0, 0, 6), L(-9, 0, -6, 0), L(0, 6, 0, 10),
                  L(-2.6, -2, 2.6, 0), L(-2.6, 2, 2.6, 0), L(1.2, -2.6, 1.2, 2.6)],
    },
    "compressor": {
        "zh": "压缩机", "cat": "process", "size": 16,
        "prims": [P([(-7, -5), (7, -5), (5, 5), (-5, 5)], True), L(-9, 0, -7, 0),
                  L(7, 0, 9, 0), L(0, 5, 0, 9)],
    },
    "exchanger": {
        "zh": "管壳式换热器", "cat": "process", "size": 20,
        "prims": [P([(-10, -5), (10, -5), (10, 5), (-10, 5)], True),
                  A(-10, 0, 5, 90, 270), A(10, 0, 5, 270, 90),
                  L(-4, 0, 4, 0), L(-6, 7, -6, 5), L(6, 7, 6, 5), L(-2, -7, -2, -5)],
    },
    "vessel": {
        "zh": "立式容器", "cat": "process", "size": 18,
        "prims": [P([(-5, -8), (5, -8), (5, 8), (-5, 8)], True),
                  A(0, 8, 5, 0, 180), A(0, -8, 5, 180, 360)],
    },
    "tower": {
        "zh": "塔器", "cat": "process", "size": 26,
        "prims": [P([(-4, -13), (4, -13), (4, 13), (-4, 13)], True),
                  A(0, 13, 4, 0, 180), A(0, -13, 4, 180, 360),
                  L(-4, -4, 4, -4), L(-4, 2, 4, 2), L(-4, 8, 4, 8)],
    },
    "filter": {
        "zh": "过滤器", "cat": "process", "size": 12,
        "prims": [L(-8, 0, 0, 0), L(0, 0, 8, 0), L(0, 0, -4, 6), L(0, 0, 4, 6),
                  L(-4, 6, 4, 6), L(-8, 0, -8, -3), L(8, 0, 8, -3)],
    },
    "instrument_local": {
        "zh": "就地仪表", "cat": "process", "size": 12,
        "prims": [C(0, 0, 5), L(-8, 0, -5, 0), L(5, 0, 8, 0)],
    },
    "instrument_panel": {
        "zh": "盘装仪表", "cat": "process", "size": 12,
        "prims": [C(0, 0, 5), L(-5, 0, 5, 0), L(-8, 0, -5, 0), L(5, 0, 8, 0)],
    },
    "instrument_dcs": {
        "zh": "DCS仪表", "cat": "process", "size": 12,
        "prims": [C(0, 0, 5), L(-3.5, -3.5, 3.5, 3.5), L(-3.5, 3.5, 3.5, -3.5),
                  L(-8, 0, -5, 0), L(5, 0, 8, 0)],
    },
    "meter_flow": {
        "zh": "流量计", "cat": "process", "size": 12,
        "prims": [L(-8, 0, 8, 0), P([(-3, 3), (3, 3), (0, -3)], True)],
    },
}


def symbols_by_category():
    out = {}
    for name, s in SYMBOLS.items():
        out.setdefault(s["cat"], []).append((name, s["zh"]))
    for k in out:
        out[k].sort()
    return out


# --------------------------------------------------------------------- ports
# (x, y, outward direction in degrees) in the symbol's own coordinates.
# These are the exact lead ends, so a route drawn from a port to a port meets
# the symbol with no gap - guessing them is what left the first drafts
# disconnected.
_VALVE = {"l": (-8.0, 0.0, 180.0), "r": (8.0, 0.0, 0.0)}

PORTS = {
    "valve_gate": dict(_VALVE, t=(0.0, 4.5, 90.0)),
    "valve_globe": dict(_VALVE, t=(0.0, 4.5, 90.0)),
    "valve_ball": dict(_VALVE, t=(0.0, 4.5, 90.0)),
    "valve_butterfly": dict(_VALVE, t=(0.0, 4.5, 90.0)),
    "valve_check": dict(_VALVE),
    "valve_control": dict(_VALVE, t=(0.0, 8.5, 90.0)),
    "valve_relief": dict(_VALVE, t=(3.5, 8.0, 0.0)),

    "pump_centrifugal": {"l": (-9.0, 0.0, 180.0), "t": (0.0, 10.0, 90.0)},
    "pump_recip": {"l": (-9.0, 0.0, 180.0), "t": (0.0, 10.0, 90.0)},
    "compressor": {"l": (-9.0, 0.0, 180.0), "r": (9.0, 0.0, 0.0), "t": (0.0, 9.0, 90.0)},
    "exchanger": {"l": (-15.0, 0.0, 180.0), "r": (15.0, 0.0, 0.0),
                  "t1": (-6.0, 7.0, 90.0), "t2": (6.0, 7.0, 90.0), "b": (-2.0, -7.0, 270.0)},
    "vessel": {"t": (0.0, 13.0, 90.0), "b": (0.0, -13.0, 270.0),
               "l": (-5.0, 0.0, 180.0), "r": (5.0, 0.0, 0.0)},
    "tower": {"t": (0.0, 17.0, 90.0), "b": (0.0, -17.0, 270.0),
              "l": (-4.0, 0.0, 180.0), "r": (4.0, 0.0, 0.0)},
    "filter": {"l": (-8.0, 0.0, 180.0), "r": (8.0, 0.0, 0.0), "b": (-8.0, -3.0, 270.0)},
    "meter_flow": {"l": (-8.0, 0.0, 180.0), "r": (8.0, 0.0, 0.0)},
    "instrument_local": {"l": (-8.0, 0.0, 180.0), "r": (8.0, 0.0, 0.0), "b": (0.0, -5.0, 270.0)},
    "instrument_panel": {"l": (-8.0, 0.0, 180.0), "r": (8.0, 0.0, 0.0), "b": (0.0, -5.0, 270.0)},
    "instrument_dcs": {"l": (-8.0, 0.0, 180.0), "r": (8.0, 0.0, 0.0), "b": (0.0, -5.0, 270.0)},

    "res": {"l": (0.0, 0.0, 180.0), "r": (12.0, 0.0, 0.0)},
    "cap": {"l": (0.0, 0.0, 180.0), "r": (8.0, 0.0, 0.0)},
    "cap_pol": {"l": (0.0, 0.0, 180.0), "r": (8.0, 0.0, 0.0)},
    "ind": {"l": (0.0, 0.0, 180.0), "r": (13.0, 0.0, 0.0)},
    "diode": {"l": (0.0, 0.0, 180.0), "r": (10.0, 0.0, 0.0)},
    "led": {"l": (0.0, 0.0, 180.0), "r": (10.0, 0.0, 0.0)},
    "npn": {"l": (-6.0, 0.0, 180.0), "t": (1.2, 6.0, 90.0), "b": (1.2, -6.0, 270.0)},
    "contact_no": {"l": (-5.0, 0.0, 180.0), "r": (5.0, 0.0, 0.0)},
    "contact_nc": {"l": (-5.0, 0.0, 180.0), "r": (5.0, 0.0, 0.0)},
    "coil": {"l": (0.0, 0.0, 180.0), "r": (10.0, 0.0, 0.0)},
    "breaker": {"l": (-6.0, 0.0, 180.0), "r": (6.0, 0.0, 0.0)},
    "fuse": {"l": (0.0, 0.0, 180.0), "r": (12.0, 0.0, 0.0)},
    "thermal": {"l": (0.0, 0.0, 180.0), "r": (12.0, 0.0, 0.0)},
    "motor": {"l": (-5.0, 0.0, 180.0), "r": (5.0, 0.0, 0.0),
              "t": (0.0, 5.0, 90.0), "b": (0.0, -5.0, 270.0)},
    "transformer": {"t1": (-1.4, 4.0, 90.0), "t2": (1.4, 4.0, 90.0),
                    "b1": (-1.4, -4.0, 270.0), "b2": (1.4, -4.0, 270.0)},
    "ground_pe": {"t": (0.0, 2.0, 90.0)},
    "ground_sig": {"t": (0.0, 2.0, 90.0)},
    "terminal": {"l": (-4.0, 0.0, 180.0), "r": (4.0, 0.0, 0.0)},
    "button_no": {"l": (-5.0, 0.0, 180.0), "r": (5.0, 0.0, 0.0)},
    "lamp": {"l": (-8.0, 0.0, 180.0), "r": (8.0, 0.0, 0.0)},
    "junction": {"l": (0.0, 0.0, 180.0), "r": (0.0, 0.0, 0.0),
                 "t": (0.0, 0.0, 90.0), "b": (0.0, 0.0, 270.0)},
}


def symbol_ports(name):
    return PORTS.get(name, {})

