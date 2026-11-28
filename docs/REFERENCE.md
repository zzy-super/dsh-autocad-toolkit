> 本文件来自 @local/autocad-workflow 6.7.0 的原始工程文档（英文）。中文速览见仓库根目录 README。

# AutoCAD 2025 bridge for DSH

Gives the agent hands and eyes inside a live AutoCAD session, at drafting
standard rather than only primitive level: it can attach to the running
instance, set up a drawing to a discipline standard, drop in standard symbols,
dimension and annotate, build a BOM, ask what is on the sheet, and take a
screenshot to check its own work.

Tools appear as `mcp__autocadworkflow__<tool>`.

## Tools

| Tool | What it does |
|---|---|
| `autocad_status` | Version, active drawing, entity/layer counts, units, current layer |
| `autocad_start` | Launch `acad.exe`, optionally open a `.dwg`, attach over COM |
| `autocad_lisp` | Evaluate one AutoLISP expression, return its value — the power tool |
| `autocad_command` | Push a raw command string through `SendCommand` |
| `autocad_query` | Model-space entities as `handle\|type\|layer` lines plus a count |
| `autocad_capture` | Screenshot the AutoCAD window and return the PNG |
| `autocad_docs` | `list` / `open` / `new` / `save` / `saveas` / `close` |
| `autocad_setup` | Discipline standard: units, GB layers, GB text styles, `DSH_DIM` dim style, linetypes |
| `autocad_sheet` | GB frame (25 mm binding edge) + 180×56 title block, filled |
| `autocad_symbol` | Standard symbol library — list / insert / sheet |
| `autocad_connect` | Route orthogonal pipes/wires **port to port** |
| `autocad_annotate` | Dimensions, leaders, balloons, centrelines, text |
| `autocad_table` | Ruled BOM / 设备表 / 材料表 |
| `autocad_extract` | Read model space back as structured data; `mode=audit` adds checks |
| `autocad_inspect` | Identify entities with real geometry — all / window / near, filter by layer, type or text |
| `autocad_edit` | move / copy / array / rotate / scale / mirror / erase / offset / setprop / settext by handle |
| `autocad_view` | Deterministic framing (extents / window / center / entity / scale) before a capture |
| `autocad_attrib` | Read / write / tabulate block attributes (位号, 管号, BOM columns) |
| `autocad_block` | List block definitions with reference counts, redefine stale ones in place, purge |
| `autocad_sentry` | Snapshot the drawing's structure, diff it, return a verdict + exit code |
| `autocad_lint` | Check a .dwg (or a folder of them) on disk without opening it |
| `autocad_layer` | Read and reorganise layers: create / set / rename / move entities / delete |
| `autocad_recognize` | Read the drawing as structure: census, symbols + their labels, anomalies |
| `autocad_plot` | Plot the active layout to PDF and verify the file |

## Disciplines

`autocad_setup` takes `discipline` = `mech` | `elec` | `process` and installs the
matching layers (机械: 粗实线/细实线/中心线/虚线/尺寸/文字/剖面线/标准件/焊接/基准;
电气: 主回路/控制回路/电气符号/端子/接地/线号/位号; 工艺: 设备/管道/管道-辅助/
仪表信号/仪表/设备位号/管号/阀门).

## Wiring symbols together

Every symbol that takes a line declares its **ports** — the exact lead ends, in
the symbol's own coordinates, each with an outward direction. `autocad_symbol
action=insert` returns them in world coordinates:

```
inserted breaker as tag 'QF1'
  ports: l=(60.0,164.0)@270  r=(60.0,176.0)@90
```

`autocad_connect` then routes between ports by tag:

```json
{"items": [
  {"from": {"tag": "QF1", "port": "l"}, "to": {"tag": "KM1", "port": "r"}},
  {"from": {"tag": "KM1", "port": "l"}, "to": {"point": [60, 196], "dir": 90}}
]}
```

The router leaves and enters along each port's own direction and caps its stub
at a third of the span, so the polyline meets the symbol exactly — no gap, no
overshoot. **Hand-placed lines will not line up**: leads differ per symbol and
rotation moves the ports, which is exactly what went wrong before this tool
existed. Ports are also what make rotation safe — rotate a valve 90° and its
`l`/`r` ports become the bottom/top ports automatically.

Tags live for the lifetime of the document (a `new`/`open` clears them), and are
stored per drawing name in `%LOCALAPPDATA%\dsh-autocad\placements.json`.



## Symbol library

48 schematic symbols, inserted as real blocks on layer 0 so they take the colour
and linetype of the target layer:

* **工艺 P&ID** — 闸阀, 截止阀, 球阀, 蝶阀, 止回阀, 气动调节阀, 安全阀, 离心泵,
  往复泵, 压缩机, 管壳式换热器, 容器, 塔器, 过滤器, 流量计, 就地/盘装/DCS 仪表
* **电气** — 电阻, 电容, 极性电容, 电感, 二极管, LED, NPN, 常开/常闭触点, 线圈,
  断路器, 熔断器, 热继电器, 电动机, 变压器, 保护接地, 信号地, 端子, 常开按钮,
  指示灯, 连接点
* **机械** — 表面粗糙度(两种), 基准符号, 角焊缝, 焊接基本符号, 中心孔, 外螺纹,
  键槽, 滚动轴承, 六角头螺栓, 剖切符号, 局部放大标记, 中心十字线

Block names carry a content hash (`DSH_VALVE_GATE_1a2b3c4d`), so editing a symbol
produces a new block instead of corrupting drawings that already reference it.

These are schematic symbols, not a company standard library. Replace or extend
them in `acad_standards.py`; `autocad_symbol(name=...)` picks up the change on
the next call, and `action=sheet` renders the whole library for review.

## How it is wired

```
DSH agent
  └─ mcp__autocadworkflow__*          (@deepseek-ai/dsh-mcp-client, stdio)
       └─ autocad-workflow-server.py  (Anaconda Python, pywin32)
            ├─ COM  AutoCAD.Application   attach to the running instance
            ├─ SendCommand("(load …)")    AutoLISP on AutoCAD's own UI thread
            └─ acad_domain.py             standards data → AutoLISP
                 acad_standards.py        layers, styles, sheets, symbols
```

* **Writes go through AutoLISP, not COM.** One `(load ...)` is one command, so a
  single `U` undoes the whole batch, and there is no `RPC_E_CALL_REJECTED` on
  every call.
* **The expression is written to a `.lsp` file and loaded from disk.** Passing it
  as a string literal and `(read)`ing it back breaks on Chinese: GBK trail bytes
  can be `0x5C` (`\`) or `0x22` (`"`), so the second parse corrupts the source and
  the call hangs.
* **ActiveX instead of interactive commands wherever a prompt is possible.**
  Linetype loading (`vla-load`), dimension-style creation (`vla-add`) and
  radial/diametric/angular dimensions (`AddDimRadial` etc.) never prompt. The
  `-LINETYPE` and `-DIMSTYLE` commands *do* prompt when the item already exists,
  which is a hang.

### Process lifetime: what is resident, what is not

* **The MCP server is resident.** `dsh-mcp-client` spawns
  `autocad-workflow-server.py` as a `stdio` child when the session starts and
  keeps it for the whole session; `failOnStartupError: false` means a failed
  start only disables this tool set. It exits with DSH.
* **AutoCAD is not.** The server attaches to the running `AutoCAD.Application`
  instance on the first call (`GetActiveObject`) and starts `acad.exe` only when
  asked (`autocad_app action=start`) or when no instance exists.
* **State lives on disk.** Captures (`captures/`), approved baselines and
  snapshots (`%LOCALAPPDATA%\dsh-autocad\{baselines,snapshots}`) and AutoLISP
  scratch files survive a DSH restart.
* **Rules and object reactors live inside AutoCAD.** They run in CAD's own event
  loop and are armed per AutoCAD session; restarting AutoCAD loses them until
  `autocad_watch action=start` runs again.

## Reading and editing what is already there

`autocad_inspect` returns geometry, not just handles:

```
94  LINE       [粗实线]  0,0  100,0
96  CIRCLE     [细实线]  c=50,30  r=20
97  ARC        [细实线]  c=150,30  r=15  a=0..90
98  TEXT       [文字]    txt=测试文字 ABC  p=10,80  h=5  rot=0
9A  INSERT     [电气符号] blk=DSH_BREAKER_2f586e47  p=60,170  rot=90  s=1
```

Angles come back in degrees. `mode=near{point,radius}` answers "what is at this
point" — and it deliberately measures *occupancy*, not outline distance, because
`ssget`'s crossing window cannot see a shape that entirely encloses the point; a
point inside a 20 mm circle is 0 mm from it, not 20.

`autocad_edit` then acts on those handles. It is built on ActiveX (`vla-move`,
`vla-rotate`, `vla-offset`…), so a wrong handle counts as a failure instead of
stalling on a pick prompt, and `vla-rotate` takes the angle in radians — the
degree/radian boundary lives in one place.

`autocad_view` exists because a whole-window screenshot is far too coarse to
judge a sub-millimetre gap: frame the view first, then capture.

## Block attributes

Attributes are where production data lives — 设备位号, 管线号, BOM columns — and
they are what `ATTEDIT` and AutoCAD's data extraction understand. A symbol can be
inserted with them:

```json
{"action": "insert", "name": "vessel", "x": 80, "y": 200,
 "attrs": ["位号", "名称"], "values": {"位号": "V-101", "名称": "原料罐"}}
```

The block hash includes the attribute tag list, so an attribute-bearing block is
a distinct definition from the plain one. Two details matter:

* the INSERT carries `(66 . 1)` and is followed by `ATTRIB` entities and a
  `SEQEND` — without the flag the attributes are orphan entities `ATTEDIT` will
  not see;
* `ATTDEF`/`ATTRIB` default to the `Standard` text style, which has no CJK
  glyphs, so the style is named explicitly or a Chinese tag renders as `???`.

`autocad_attrib mode=table` emits one row per reference in a chosen column order,
which feeds straight into `autocad_table` for a 设备表 or 材料表.

## Block lifecycle

Block names carry a content hash, so improving the library never silently
changes existing drawings — but that also leaves old drawings on old geometry.
`autocad_block action=list` flags blocks that no longer match the library and
`action=redefine` rebuilds them **under their existing name**, which is what
makes every insertion pick up the new geometry while keeping its position, scale
and rotation. Redefinition deliberately keeps the name, so "is it current?" can
never be answered from the name alone; the server records each upgrade per
drawing in `%LOCALAPPDATA%\dsh-autocad\upgraded.json`.

## The drawing sentinel

`autocad_sentry` is the CAD counterpart of the UE workflow's sentinel: one call
answers "what did that change do", with a verdict and an exit code instead of a
screenshot to eyeball.

```
snapshot "base"  ->  [edit]  ->  verdict "base"
```

A snapshot records every entity's type, layer, shape (position-independent) and
position, plus block attributes, the layer table and the connectivity/audit
checks. A verdict re-reads the drawing, diffs it and classifies:

| verdict | exit | meaning |
|---|---|---|
| `NO_CHANGE` | 0 | nothing differs |
| `ANNOTATION_ONLY` | 0 | text/dimension/attribute edits, label nudges |
| `GEOMETRY_MOVED` | 2 | geometry translated — exact delta reported |
| `GEOMETRY_CHANGED` | 2 | an entity's shape or size changed |
| `STRUCTURE_ADDED` | 2 | new geometry appeared |
| `LAYER_CHANGED` | 2 | layer table or membership changed |
| `STRUCTURE_REMOVED` | 3 | geometry disappeared |
| `CONNECTIVITY_BROKEN` | 3 | a wire stopped landing on its ports |
| `TEXT_LOST` | 3 | text degraded to `???` |

Because it judges the drawing database rather than pixels, "moved +0.001 mm" is
exact, and the connectivity regression is caught even when the picture still
looks fine — which is precisely the failure mode that started this.

Two rules keep it from crying wolf: moving a label counts as annotation, not
geometry; and an increase in unattached ports only counts as broken when nothing
was added (a new symbol brings unused ports with it).

Snapshots live in `%LOCALAPPDATA%\dsh-autocad\snapshots`.

## Warm start and the hot path

The composer switch owns this process: selecting **CAD2026** starts it, any other
mode kills it. Because of that, the server does its expensive work **at startup**
instead of on the first tool call — a background warmer attaches the AutoCAD COM
object, ensures the trusted-path entry, and probes the hot channel. "Loaded" and
"ready" are the same moment.

When `cad-hot-bridge` is listening on 127.0.0.1:9421, the most frequent calls take
the socket instead of the file round trip:

| tool | hot | cold fallback |
|---|---|---|
| `autocad_status` | `status` — ~15 ms, compact | full LISP status incl. layer table |
| `autocad_command` | `send` — synchronous, in-context | `SendCommand` + poll |
| `autocad_view mode=extents` | `zoom` | `ZOOM _E` |

Everything else (inspect, extract, annotate, symbols, connect, sentry, edits)
still runs through AutoLISP, because those are commands and database queries the
listener does not implement — and the cold path is what makes the hot path
optional rather than load-bearing. Callers see one difference only: `channel=hot`
appears in the status text.

If the listener is down, a hot call returns nothing and the tool silently uses the
cold path — verified by stopping the listener and reading the full status.

## Rules: the agent's judgement, running inside AutoCAD

`autocad_watch action=rule` installs a LISP body that AutoCAD evaluates after
every matching command — **whether or not this agent is running**. That is the
difference between a remote control and a policy engine: the reasoning lands in
the drawing's event loop and keeps working after the turn that wrote it ended.

### The library

Ad-hoc LISP strings die with the session, so the useful ones are built in and
persisted:

```
$ autocad_watch action=library
    cjk-guard    [always]  report text that lost Chinese (contains '?')
    dim-style    [always]  report dimensions not using the DSH_DIM style
    layer0-fix   [always]  move anything stranded on layer 0 to 文字 (writes)
    tag-dup      [always]  report duplicated symbol tags written as XDATA
    unlabelled   [always]  report block references that carry no DSH_META tag
armed (saved): none - use action=install name=<rule>

$ autocad_watch action=install name=unlabelled
armed 'unlabelled'  [always]  report block references that carry no DSH_META tag
  rules=3  saved: it will be restored by action=start next session
```

`install` writes the selection to `%LOCALAPPDATA%\dsh-autocad\rules.json`, and
`action=start` re-arms it:

```
$ autocad_watch action=start
reactor armed: commands only
  restored rules: unlabelled, tag-dup

$ autocad_watch action=read
  rules fired: 4  (cjk-guard×1  layer0-fix×1  unlabelled×1  tag-dup×1)
  20261116.213336  rule cjk-guard  -> LOST-CJK 1
  20261116.213336  rule layer0-fix -> layer0-clean
  20261116.213336  rule unlabelled -> all-labelled
  20261116.213336  rule tag-dup    -> tags-ok
```

That is the whole point: four checks ran on one hand-typed `REGEN`, inside
AutoCAD, with no tool call from the agent.

### A guardrail that reports, and one that repairs

```
$ autocad_watch action=rule name=cjk-guard trigger=always \
    lisp='(progn (setq s (ssget "_X" (list (cons 0 "TEXT")))) … )'
rule installed: 'cjk-guard'  trigger=always  rules=1

# … the user keeps working, then runs any command …

$ autocad_watch action=read
  rules fired: 3  (cjk-guard×2  layer0-fix×1)
  20261116.213132  rule cjk-guard -> LOST-CJK 1
  20261116.213132  rule layer0-fix -> layer0-fixed 1
```

And one that repairs — moving anything stranded on layer 0 to 文字:

```
$ autocad_query layer=0     → 0        (empty before the fix, verified after)
```

Details that matter:

* `trigger` is `always` or a command name, so a rule can react only to `LINE` or
  only to `_MOVE`.
* A rule runs in `vlr-commandEnded` — after the command finished, not mid-edit.
  Database writes work there (the layer fix above is a write and it stuck), but
  keep such rules small and idempotent; a rule that throws is caught and logged.
* Installing a rule re-installs the reactors. A reactor from an older build keeps
  calling the old callback, and the rule then silently never fires.
* At most 12 rules; adding a 13th drops the oldest. `action=rules` lists them,
  `action=clearrule` removes one or all.

## Watching hand edits

`autocad_watch` is the only channel that sees work the agent did not do. It arms
AutoLISP reactors that append one line per event to a journal; the server only
reads that file, so reading is safe even while a command is running.

```
$ autocad_watch action=start objects=true
reactor armed: commands + entity changes (up to 300 entities)

$ autocad_watch action=read
events: 2  since the journal was cleared
  commands: REGEN×1
  entities changed: 1  (2E2×1)
last 2:
  20261116.212105  cmd REGEN  dbmod=17
  20261116.212106  obj 2E2  modified
```

Two reactors, two questions:

| reactor | answers | cost |
|---|---|---|
| `vlr-command-reactor` | *what ran* (`:vlr-commandEnded` → command name) | one line per command |
| `vlr-object-reactor` | *what changed* (`:vlr-modified` / `:vlr-erased` per handle) | one line per entity event |

The object reactor is what makes this worth having: **a grip drag is not a
command**, so the command log alone cannot see a hand-moved symbol.

Both callbacks only append to the journal. They deliberately do not touch the
database — an object reactor fires *mid-edit*, and mutating from there is how you
corrupt a drawing. The agent acts on the next turn through the normal write path,
which has full power.

Limits worth knowing: object tracking attaches to entities that exist at
`start` time (re-arm after anything that recreates them), and it must be
installed once per AutoCAD session.

## The mechanical tier is owned by the switch too

`scripts/llm-small.py` and `acad_digest.py` are the UE chain's pattern ported to
CAD: **the full report goes to disk, only a digest enters the context.**

Models live in `D:\Program Files\LocalAi\models` (`OLLAMA_MODELS`). Two are
installed: `llama3.2:1b` (1.23 GB, the default) and `qwen2.5:0.5b` (0.37 GB).

The 0.5B was tried first and rejected on evidence: asked to summarise a 7-drawing
sweep it enumerated the input line by line instead of summarising (19 lines of
"1 个实体类型"). The same prompt on the 1B produced exactly what the three-clause
instruction asked for:

```
digest[model:llama3.2:1b] of lint:
图纸数量: 7
有问题的图纸数量: 0
出现最多的两个图层名: "文字"、"图框"
full text: %LOCALAPPDATA%\dsh-autocad\toolout\lint-20261116_215600.txt
```

The association is not hardcoded — the composer button owns it:

| button state | model |
|---|---|
| CAD2026 selected | loaded with `keep_alive=30m`, re-pinned by the supervisor every ~60 s |
| any other mode / 关 | unloaded immediately (`keep_alive: 0`) |

So `digest: "auto"` means "use the model **if the button has it resident**". With
the button off there is no model to call and the digest falls back to a
rule-based extract that needs no model and never invents a line:

```
$ autocad_lint path=<demo> digest=auto
digest[rules] of lint:
file: …/dsh-demo-elec.dwg
drawing=dsh-demo-elec.dwg  acadver=25.0  units=4  layers=18  blocks=8
problems: none detected
…
（共 57 行，已按规则筛出 21 行）
full text: %LOCALAPPDATA%\dsh-autocad\toolout\lint-20261116_214731.txt
```

`/state` reports it, and the composer tooltip appends 小模型驻留 / 未驻留 /
未下载 — so the button tells the truth about what it is holding.

## Headless write: changing many drawings at once

`autocad_lint` proved the headless core can read. `autocad_batch` is the write
side, and it is built around one rule: **the original is never the file that gets
edited.**

```
copy → run the form on the copy → QSAVE → verify → publish
```

```
$ autocad_batch path=<demo> limit=7 lisp="(progn (entmake …) (princ))"
batched 7 drawing(s): ok=7 failed=0
  dsh-demo-elec.dwg   -> …\batch-out\dsh-demo-elec.dwg   23947->39342 B  0.6s
      verified: model=57 layers=18 - 1 layer-0 strays
  dsh-demo-mech.dwg   -> …\batch-out\dsh-demo-mech.dwg   22429->41616 B  0.5s
      verified: model=90 layers=16 - 1 layer-0 strays
  …
```

Every `model=` count is one higher than the source drawing, and the "1 layer-0
stray" is the marker text the batch just added — so the verify step is reporting
what the operation actually did, not a cached census.

Rules that keep it safe:

* `out_dir` (default `<dir>\batch-out`) is where results land. `inplace=true`
  exists, but it copies the original to `.bak-<stamp>` first.
* The form is inlined into a `.scr` as one `(progn …)`; `(load …)` is cancelled by
  SECURELOAD in this context, same as on the read side.
* Every output is re-linted before the caller sees it, so a batch that silently
  produced an empty drawing cannot pass as success.

## The recognition ladder

Never reach for a lower rung when a higher one answers:

| rung | channel | exact? | use for |
|---|---|---|---|
| 1 | API — `entget`, `inspect`, `recognize` | exact | everything the drawing holds |
| 2 | **table API** — `inspect detail=tables` | exact | `ACAD_TABLE` cell text |
| 3 | OCR — `capture ocr:true` | approximate | only what nothing stored: what actually rendered |
| 4 | pixels — `capture diff:true` | geometric | questions structure cannot express: overlap, gaps |

Table cells looked like OCR territory because they are not TEXT entities — but the
table object holds them, so they belong on rung 2. The difference is not academic;
same table, two channels:

| | `inspect detail=tables` | OCR |
|---|---|---|
| 位号 column (`P-101` …) | all four | **column skipped entirely** |
| 离心泵 | 离心泵 | 禺心泵 |
| Q345R | Q345R | 345R |
| row/column structure | exact 6×6 | none |
| errors | 0 | 3+ |

So OCR is reserved for the one question the API cannot answer: what the sheet
actually looks like once rendered.

`ocr` enforces the ladder instead of just documenting it: every recognised line
is cross-checked against the real TEXT/MTEXT entities and tagged `[api]` or
`[ocr-only]`. On the demo BOM the honest answer is **`25 line(s), 0 confirmed by
the API, 25 api-miss`** — and the fix for that is `detail=tables`, not OCR.

## 18 tools, not 26

Twelve verbs were really one verb each, so they were merged: the parameter
`path`/`limit`/`timeout` had been declared three times, and every extra name is
one more thing to choose wrongly.

| merged tool | absorbs | why |
|---|---|---|
| `autocad_app` | status, start, docs | the session itself |
| `autocad_draw` | setup, sheet | both mean "prepare the sheet" |
| `autocad_run` | lisp, command | one escape hatch, two modes |
| `autocad_headless` | lint, batch | same accoreconsole, read or write |
| `autocad_inspect` | + query | `detail:"handles"` is the old query |
| `autocad_recognize` | + extract | `checks:true` is the old connectivity/audit |
| `autocad_capture` | + view | `frame:` is the old view |

23,060 → 19,946 JSON chars, and the surface reads as a workflow:
**app · draw · symbol · connect · annotate · table · attrib · block · inspect ·
recognize · edit · layer · capture · sentry · run · headless · plot · watch**.

## OCR: read the drawing without spending image tokens

Windows already ships an OCR engine with a zh-Hans-CN recognizer — exactly what a
GB drawing contains. `autocad_capture ocr=true` runs it over the capture and
returns every line with a drawing coordinate:

```
$ autocad_capture bbox=[15,8,205,72] scale=2 ocr=true
ocr: 25 line(s)
  设备一览表   at (109.9,62.5) h=7.7
  名称        at (64.1,52.5) h=5.8
  反应器       at (64.1,34.7) h=5.8
  316L        at (154.9,35.3) h=4.6
  立式        at (184.8,16.7) h=5.8
```

0.3 s, no model, no image tokens. It is honest about its limits, measured on that
same table: the thin SHX 位号 column was **skipped entirely**, 离心泵 came back as
禺心泵, and Q345R as `345R`. So it reads; it does not verify. For "is it there and
roughly where", OCR is enough; for "is it exactly right", the pixel gate is.

## The pixel gate: the half the sentinel cannot see

`sentry` compares structure, so it knows handle `2F2` moved. It cannot know the
label now sits on top of the valve, because overlap is not a property of any
single entity — it only exists in the render. `autocad_capture` closes that hole:

```
$ autocad_capture bbox=[92,88,150,120] approve=true baseline=valve_area
baseline approved: valve_area

$ autocad_capture bbox=[92,88,150,120] diff=true baseline=valve_area
diff vs 'valve_area': no significant change (3 px, below the noise floor)

# … move one label 14 mm down …

$ autocad_capture bbox=[92,88,150,120] diff=true baseline=valve_area
diff vs 'valve_area': 0.055% changed (1482 px)
  changed region: (129.9,88.1)-(138.9,104.5) drawing units
  region 1: 0.12% of frame at (1550, 615, 1630, 699) px
  region 2: 0.12% of frame at (1740, 615, 1790, 699) px
  … region 5 is where the text landed
```

Deliberately model-free: a 1B on the CPU cannot see, and a pixel diff does not
need to reason. The design follows `ue_judge` — structure first, and only when
the structure is unchanged or the change is unexplained does the render get
compared, with the answer mapped back into drawing units.

Three knobs carry the honesty, and all three are per-call:

* `diff_threshold` — per-channel difference (0-255) that counts as changed.
  Default `24`, so an antialiased edge does not count; `6` catches a one-shade
  change, `1` is the practical floor.
* `diff_min_px` — noise floor in pixels. Default `40`, because a rerender is
  never bit-identical (crosshair, UCS icon move a few pixels); `0` reports every
  changed pixel.
* `diff_min_pct` — treat a change below this percentage of the frame as noise.
  Default `0`; `0.1` is a "one part in a thousand" gate.

The report itself is precise to `0.001%` of the frame and the changed bbox is
mapped back to drawing units, so a 0.2 mm nudge reads as `0.017% (622 px)` at the
defaults, and `0.024% (898 px)` once the gate is opened:

```
$ autocad_capture diff=true baseline=valve_area diff_threshold=6 diff_min_px=0 diff_min_pct=0.1
diff vs 'valve_area': 0.024% changed (898 px)
  changed region: (133.3,136.1)-(160.8,141.0) drawing units
```

Both capture paths (PrintWindow and the screen-grab fallback) run the same
post-processing; before that fix the fallback silently skipped cropping, the
baseline and the diff, and the caller could not tell.

## The camera: deterministic framing

A screenshot of the whole AutoCAD window spends most of its pixels on the ribbon
and the status bar, which is why a 0.5 mm gap is invisible in it. `autocad_capture`
now frames and crops like the UE chain does:

1. `bbox: [x0,y0,x1,y1]` runs `ZOOM _W` on that rectangle first.
2. The largest visible child window is the drawing viewport — found by
   `EnumChildWindows`, not by a hard-coded inset, so it survives ribbon state,
   docked panels and resizing.
3. `SCREENSIZE` trims the model/layout tabs the child window still includes.
4. The crop is upscaled by `scale`, then capped at 2400 px on the long side — a
   3x upscale of a full viewport produced a 7632 px image that got downsampled
   back anyway.

Before: `2556x1528` of full window. After: `2400x1127` of drawing only.

## Metadata: the drawing carries its own facts

Every symbol inserted by `autocad_symbol` gets XDATA (app `DSH_META`): `kind`,
`lib`, `tag`, `label`. It survives save, copy and reopening, and it turns
recognition from inference into lookup.

The test that matters — a gate valve at (130,100) tagged `HV-201`, with a loose
`V-101` text only 4 mm away and a vessel 26 mm away:

| | result |
|---|---|
| proximity only | `valve_gate → V-101` (wrong), vessel unlabelled |
| with XDATA | `valve_gate → HV-201`, `vessel → V-101`, **and the stray text is reported as free text** |

XDATA is authoritative: a symbol carrying it never consumes nearby text, so a
wrong-looking label shows up as a stray instead of silently rebinding. Symbols
without metadata (hand-drawn, or from before this change) still fall back to
proximity, and the report counts both: `(2 carry XDATA, 0 unidentified)`.

## In-process LISP (the fast path)

`autocad_lisp` and every tool built on it now evaluate LISP **inside AutoCAD**
through `acedEvaluateLisp`, reached from the hot-bridge plugin. Measured on the
same selection query:

| path | median |
|---|---|
| in-process (`acedEvaluateLisp`) | **2.7 ms** |
| file + `SendCommand` + poll (fallback) | 79.6 ms |

That is **29x**, and it also retires the escaping problem: the expression travels
as JSON, so multi-line source and Chinese string literals need no `_lisp_str`
treatment at all (which is what the GBK trail-byte hangs were about).

**It is read-only, and that is not a limitation of taste.** Two hard lessons:

* `(vla-load …)` evaluated off-context **wedged the interpreter permanently** —
  afterwards even `(+ 1 1)` returned nil and the cold `(load …)` path never ran
  again. Only restarting AutoCAD cleared it.
* `entmod` (a database write) off-context **took AutoCAD down**.

So the fast path is limited to `ssget` / `entget` / `getvar` / arithmetic, which
is exactly where the latency used to hurt. Anything that mutates the database,
touches ActiveX or runs a command is detected by `_hot_safe()` and goes down the
file path — slower, but it is the path the command line has always executed.

Three more things had to be discovered the hard way:

* **The export is C++-mangled**: `?acedEvaluateLisp@@YAHPEB_WAEAPEAUresbuf@@@Z`.
  A plain `GetProcAddress("acedEvaluateLisp")` fails, which reads as "not
  exported". `LoadLibrary("accore.dll")` also fails standalone — it only works
  from inside the process, via `GetModuleHandle`.
* **It answers 1, not RTNORM (5100).** Gating on 5100 makes every call look like a
  failure with a nil result. Decode the resbuf whenever one comes back.
* **It deadlocks inside a command context.** Called from
  `ExecuteInCommandContextAsync`, nested lists and `(vl-load-com)` hang for the
  full timeout; called straight from the socket thread they answer in
  milliseconds. LISP is therefore evaluated off-context, and only the
  command-flagged ops still use the context.

`acutRelRb` is not exported, so the result resbuf is left to the session: a few
dozen bytes per call, chosen over calling `free()` across CRTs.

## Headless: checking files nobody has open

`autocad_lint` runs `accoreconsole.exe` — AutoCAD's headless core — over a `.dwg`
on disk. No window, no COM, and no effect on the drawing the user is working in.
About **0.5 s per drawing**, so a folder sweeps in seconds:

```
linted 6 drawing(s), 0 with findings
```

It reports the census by type and layer, layer-0 strays, text that lost Chinese,
insert/table/block counts and extents. Two traps, both measured here:

* `/l file.lsp` on the accoreconsole command line is **accepted and ignored** —
  the script then reports "no function definition" for everything it defined.
* `(load "…")` inside the script is **cancelled by SECURELOAD**
  ("文件加载已取消") because the temp folder is not in `TRUSTEDPATHS`.

So the checks are inlined into the `.scr` as one `(progn …)` per line: script input
is command input, not a file load, and security never applies. The report file is
written in the **ANSI codepage**, so it is decoded as GBK — reading it as UTF-8
mojibakes every Chinese layer name, which is the most interesting data in it.

## Recognition: reading the drawing

`autocad_recognize` answers "what is on this sheet", not "give me the handles":

```
entities=62
types: TEXT 29, LINE 12, LWPOLYLINE 11, INSERT 9, CIRCLE 1
layers: 标题栏 27, 设备 9, 管道 8, ...
symbols: 9 in 7 kinds
  pump_centrifugal x1   P-101 进料泵
  vessel         x2   V-102, V-101
  valve_gate     x2   HV101
unlabelled symbols: 1 -> valve_gate@FF
problems: none detected
```

Each symbol is grouped by its library kind and paired with the nearest text inside
`label_radius`. Pairing is one-to-one, so a symbol does not steal the tag of the
symbol next to it — which is what makes `unlabelled symbols` trustworthy: a gate
valve sitting 27 mm from a vessel tagged `V-102` is reported as unlabelled, because
`V-102` already belongs to the vessel.

Text on frame/title layers is excluded from the orphan count; counting it buried
the real finding under twenty harmless rows.

It also flags lost Chinese (`?`), duplicated text, entities stranded on layer 0,
and anything drawn outside the sheet frame. Use it before editing; use
`autocad_inspect` when you need exact geometry for a handle.

## Tables

`autocad_table` writes a **real `ACAD_TABLE`** by default: one object, double-click
editable, and visible to AutoCAD's data extraction. The optional `title` becomes a
merged row above the header. `native=false` forces the old ruled-lines form.

Two names to remember: the entity's DXF type is `ACAD_TABLE` (a filter for `TABLE`
matches nothing — the tool maps the alias), and the ActiveX members are
`Rows`/`Columns`/`SetText`/`SetColumnWidth`, so `vla-get-rowcount` does not exist.

## Plotting

```json
{"path": "…/drawing.pdf", "paper": "ISO_A3_(420.00_x_297.00_MM)"}
```

`autocad_plot` sets the layout to `DWG To PDF.pc3`, the named media, paper units
mm, extents, centred, scaled to fit, then calls `vla-PlotToFile`. Call it with no
`path` to list the media names the driver actually has.

**BACKGROUNDPLOT must be 0.** With background plotting on (the default), both
`vla-PlotToFile` and the .NET `PlotEngine` return success and write nothing — the
job goes to a queue that never drains on this machine. The tool forces it off for
the call and restores it after, and refuses to report success unless the file
exists, starts with `%PDF-`, and is non-empty.

Never script `-PLOT` for this: its prompt sequence is not stable across
localisations, and a wrong answer hangs AutoCAD until ESC.

## Requirements

* AutoCAD 2025 (R25) installed, licensed, and **running** for most tools
  (`autocad_start` launches it).
* Anaconda/CPython with `pywin32`, plus Pillow for capture.
* DSH and AutoCAD at the **same elevation**. An elevated DSH talking to a normal
  AutoCAD fails with `0x80080005`.

## Known AutoCAD behaviour this works around

| Symptom | Cause | Handled by |
|---|---|---|
| AutoCAD pegs a core at 100% and every COM call blocks | LISP loop; `(entnext (tblobjname "BLOCK" ...))` does not reliably stop at ENDBLK when walking a block definition | block attribute tags are read from an INSERT's attributes instead of from the definition; ESC in AutoCAD aborts the evaluator |
| every symbol sits rotated by the wrong angle, arcs sweep the wrong way, wires visibly miss the leads | `entmake` angle groups (ARC 50/51, INSERT/TEXT 50) are in **radians**, while the DXF *file* format is degrees. Passing 90 stores 90 rad, which comes back as 116.6° | `acad_domain.rad()` converts at the entmake boundary; `GEOMETRY_VERSION` salts the block-name hash so drawings pick up re-built blocks instead of stale ones |
| Modal "unsigned executable" dialog, COM dies, tools hang | `SECURELOAD=1` refuses to `(load)` from an untrusted folder | the server adds its scratch folder (`%LOCALAPPDATA%\dsh-autocad`) to `TRUSTEDPATHS` via COM on first use; `SECURELOAD` itself is left alone |
| Every call times out after a prompt appeared | AutoCAD is mid-command; its dispatch proxy loses type info | `lisp()` fails fast with "AutoCAD is busy — press ESC" instead of waiting |
| `DXF 组不正确: (40 . 18.0)` from `entmake` | extra `(100 . "AcDbXxx")` subclass markers | LWPOLYLINE and symbol-table records **need** them; LINE/CIRCLE/ARC/TEXT/SOLID **must not** have them. A rejected entmake returns `nil` silently — always check |
| `PNGOUT` creates a 0-byte file and blocks | it prompts at the command line and has no scriptable form | capture renders the window with `PrintWindow(PW_RENDERFULLCONTENT)` and never touches the command line |
| capture shows the desktop, not AutoCAD | a screen grab only sees what is on top | `PrintWindow` renders the window surface, so occlusion, other virtual desktops and focus do not matter; the screen-grab fallback verifies foreground + visibility and refuses to return a wrong picture |
| Chinese renders as `?` | the default text style has no CJK font | `autocad_setup` creates `DSH_GB` with `gbenor.shx` + `gbcbig` |
| `saveas` fails with "保存文档时出错" | the target `.dwg` is already open in another document | close that document first (`autocad_docs action=close`) |

`autocad_capture` renders with `PrintWindow`, so it does not steal focus and the
screen does not flash. Only if that render comes back blank does it fall back to
raising the window and copying screen pixels.

## Configuration

| Variable | Default |
|---|---|
| `DSH_ACAD_EXE` | `D:\Program Files\Autodesk\AutoCAD 2025\acad.exe` |
| `DSH_ACAD_PROGID` | `AutoCAD.Application` |
| `DSH_ACAD_WORKSPACE` | the DSH workspace (captures land in `<workspace>/captures`) |
| `DSH_ACAD_NO_TRUST` | unset; set to `1` to skip the `TRUSTEDPATHS` edit and accept the prompt |

## Security note

Adding the scratch folder to `TRUSTEDPATHS` means anything that can write to
`%LOCALAPPDATA%\dsh-autocad` can run AutoLISP inside AutoCAD without a prompt.
To undo: in AutoCAD run `(setvar "TRUSTEDPATHS" "")`, or remove that entry from
*Options → Files → Trusted Locations*.

## Reverting

Disable the bundle from the plugin manager; nothing is installed into AutoCAD
itself, and no ObjectARX/.NET assembly is registered.
