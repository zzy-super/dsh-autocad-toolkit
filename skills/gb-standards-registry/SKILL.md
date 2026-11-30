---
name: gb-standards-registry
description: "维护 GB/HG/NB/TSG 标准台账（docs/standards.json）：只收现行版、每条核到官方页面、记录复审与下次复核、分批全量复核。含判定规则、更新时机、脚本用法与踩过的坑。"
whenToUse: "新增/更新/复核标准条目；怀疑某标准已废止或被替代；要回答“这版是不是最新/能不能宣称合规”；给 dsh-autocad-toolkit 的 docs/standards.json 做体检或补条目时。"
---

# GB 标准台账维护（dsh-autocad-toolkit）

台账 = `docs/standards.json`（唯一数据源）→ `docs/STANDARDS.md`（渲染表格）→ `docs/standards-backlog.md`（候选与不收记录）。
先读 `docs/STANDARDS.md` 的「全量复核记录」，再按下面的规则动手。

## 0. 每天最多刷新一次（按日历日，过 0 点重置）

> 完整的分层策略（T0 自检 / T1 公告增量 / T2 高风险抽查 / T3 全量）与年度成本见表：`docs/REFRESH-POLICY.md`。下面只讲闸门与 T1 的执行顺序。

节流按**本地日期**算，不是滚动 24 小时：当天刷过就不再刷；**只要过了 0 点，就算新的一天**（哪怕距上次只过了 7 分钟）。

时间戳在 `docs/standards.json` 的 `freshness`：

```json
"freshness": {
  "policy": "calendar-day",
  "last_refresh_at": "2026-11-29T18:47:00+08:00",
  "last_refresh_date": "2026-11-29",
  "last_scope": "full-217"
}
```

**动手前只过一道闸门（按日期，与标准的到期日无关）**：

```powershell
python scripts/standards-check.py --refresh-due    # exit 0 = 可以刷；exit 1 = 今天已刷过
```

- 按**本地日历日**判断：当天刷过就不再刷；**过了 0 点算新的一天**（哪怕只隔 7 分钟）。
- **不再用标准的 `next_check` 当刷新闸门**——那条按“结束日期”拦截的规则已取消，`next_check` 只用于报告与提醒。

闸门通过后：**MCP 服务器已自动抓取+解析+比对**（`standards_refresh.py`，约 1.3 s、0 token）。你只在 note 报“有命中”时才需要动手：回 openstd/std.samr 核验命中项 → 改台账 → `--mark-refreshed --scope targeted`。0 命中时什么都别做。

需要手动补救时，下面的命令仍可用（公告驱动）：

1. 打开公告列表 `cnas.spc.net.cn/cnas/newinfo/bzgglist/0`，挑发布日期/更新日期晚于 `freshness.last_refresh_at` 的期号（通常 1–3 期）；
2. 详情页抓表格 → `tmp/announce_<期号>.json`（字段：number / name / replaces / effective）；
3. 跑匹配并**留痕**：

   ```powershell
   python scripts/standards-impact.py tmp/announce_30.json --record
   ```

   `--record` 会写 `freshness.last_announcement` 与一条 history，明天从这一期之后接着看；
4. `[替代]` 命中 → 收新版、旧版移入 backlog「已确认不收」；`[同号]` 看一眼；`[同族]` 人工判断；
5. 复核真正做完后打时间戳（即使命中 0 条也要打，表示“今天的公告看过了”）：

   ```powershell
   python scripts/standards-check.py --mark-refreshed --scope targeted
   ```

> **日期字段口径**：官网没有“结束日期/有效期”这一项。`published`/`effective`/`reviewed`/`conclusion` 来自官网；`verified_at` 是我们核验那天；`next_check` 是本地算的复核提醒日（`verified_at` + 365/182 天）。
> 若官方明确某版本将被替代（新版 2026-05-01 实施），记进可选的 `ends_at`（= 新版实施日），与 `next_check` 不混用。

## 一次执行要多少时间与 token（2026-11-29 实测）

| 场景 | 命令 | 墙钟 | 输出量 | 估算 token |
|---|---|---|---|---|
| 节流判断 | `--refresh-due` | **0.20 s** | 34 字符 | ~30 |
| 无网闸门（审计+渲染+verify） | `--audit` → `render --check` → `verify.ps1` | **0.7–0.9 s** | ~1.2k 字符 | **~700** |
| 到期复核 1 条（含 1 次网页读） | 打开 source 页 | 8–15 s | 2–3k 字符 | ~1.5–2k |
| 全量 217 条 | 6 批并行 | **~27 min** | 逐批回报 | **~0.6–0.8M**（子代理内部消耗） |

结论：**日常就走前两行**（不到 1 秒、不到 1k token）；全量复核只在季度、发版前或大改后做。
`--audit` 模式只输出一行摘要（约 340 字符），完整分类表要另跑不带 `--audit` 的命令——这是为了不把每天的自检变成几千 token。

## 铁律（违反任何一条，台账就不可信）

1. **只收现行版**。判据是官方页出现「当前标准 … 现行」。被代替/废止/“部分代替”的旧版：不入台账，写进 backlog 的「已确认不收」并注明替代者。
2. **日期只能来自页面**。页面没写就 `null` + note 标「待核」，绝不推算发布月份、实施月份。
3. **来源白名单**：`openstd.samr.gov.cn`、`std.samr.gov.cn`、`www.spc.org.cn`、`webstore.spc.net.cn`、`ndls.cnis.ac.cn`、`ndls.org.cn`、`csres.com`、`www.samr.gov.cn`、`www.mohurd.gov.cn`。博客、文档站、百科、搜索结果摘要都不算证据。
4. **一个标准只留一个版本**：同一 base 号（去掉年号）不得两条同时在册。
5. **复审结论为「修订」「整合修订」** → `volatility: high`、`next_check` 缩到 6 个月（182 天）。

## 判定方法（三条最容易错）

- `std.samr` 状态页顶部的「发布于 / 实施于 / **废止**」是**时间轴节点**：废止那一行**带日期**才是真废止，否则只是标签。判断以「当前标准 … 现行」和「全部代替标准」为准。
- 「全部代替标准」= **它代替了谁**；不是“被谁代替”。
- `ndls.org.cn` 的**列表页**状态不可信：实测把 `GB/T 818-2016`、`GB/T 67-2016` 标“被代替”，把 `GB/T 845-2017`、`GB/T 848-2002` 标“作废”，而 openstd 全为现行。**冲突以 openstd 为准**，ndls 只作详情补充。
- **TSG（特种设备安全技术规范）不是 GB 标准，但同样要收**：看市场监管总局公告的施行日期；`TSG 21` 还有「第 1 号修改单」要写进条目。
- **已发布未实施 ≠ 现行**：如 `NB/T 47018.3-2026` 2026-12-26 才实施，当前仍记 2017 版。

## 数据结构（`docs/standards.json`）

每条：`number / title / discipline / category / relation / status / published / effective / reviewed / conclusion / implements / note / volatility / verified_at / next_check / source`。

- `relation`：**实现**（工具真的画）/ **字段**（BOM 与数据表取值）/ **参考**（表示法与校核依据）。
- `next_check`：常态 365 天，高变动 182 天。
- `history`：每次改动追加一条 `{date, action, note}`，渲染进文档的变更日志。

## 什么时候更新

| 触发 | 动作 |
|---|---|
| `standards-check.py` 退出码 1 | 按到期清单复核 |
| 每年 11 月 | 全量复核一轮（国标批量发布集中在 10-31 / 12-28 前后） |
| 标龄 ≥5 年 | 查“上次复审日期/结论”，结论为修订就升风险 |
| 画图/交付/发版前 | 跑 `--audit`，0 fail 才继续 |
| 发现被替代 | 立即改，不等周期 |

## 标准操作流程

**A. 新增条目**：查现行版与日期（见 `references/sources.md`）→ 写入 JSON（带 `verified_at` / `source` / `next_check`）→ `standards-render.py` → `standards-check.py --audit` 必须 0 fail → `verify.ps1`。

**B. 到期复核**：`--audit` 取清单 → 打开每条 `source` 确认四件事（标准号 / 状态 / 复审 / 是否被替代）→ 更新 `reviewed`、`conclusion`、`verified_at`、`next_check` → history → render → audit。

**C. 针对性刷新（推荐日常用）**：先读**标准公告**，只核被点名的条目 ——
读 spc「上线」页 + openstd 最新页（或 `cnas.spc.net.cn/cnas/newinfo/bzgglist/0` 公告）→ `python scripts/standards-fetch-plan.py --cache --since <last_feed_date> --out tmp/today.json`（解析/去重/裁剪一次完成）→ `python scripts/standards-impact.py tmp/today.json --since <last_feed_date> --record` →
`[替代]` 必处理、`[同号]` 看一眼、`[同族]` 人工判断；无交集就结束，不刷任何条目。详见 `references/announcements.md`。

**D. 全量复核（季度/发版前）**：分 6 批、每批 30–40 条写 `tmp/batch_N.json`，交子代理并行；提示词模板见 `references/verify-batches.md`；回收 `tmp/verify_N.json` 后合并 → render → audit。已知限制：`std.samr` 有 WAF，约 15 次请求后 403，**读不到 ≠ 没有复审**；分批正好绕开。

**D. 碰到废止/替代**：删除旧条目 → 收现行替代者 → backlog「已确认不收」记旧编号与替代者 → history 写清。

## 脚本

```powershell
python scripts/standards-check.py            # 到期表
python scripts/standards-check.py --audit    # 结构审计：非现行/缺来源/缺日期/重复 → 必须 0 fail
python scripts/standards-check.py --live     # 逐条探官方页（本机常被 SSL/403 挡住）
python scripts/standards-render.py           # 重生成 docs/STANDARDS.md 的表格与日志
python scripts/standards-render.py --check   # 文档是否落后于 JSON
```

`verify.ps1` 已接 `--audit`，所以“只收现行 + 来源可核”不是靠记性。

## 坑清单（全部踩过）

- 网传的 `GB/T 4457.4-2023` **不存在**，`2023-12-28` 是复审日期。
- `GB/T 150.1~.4` 已到 **2024 版**，2011 版废止。
- `GB/T 20801` 2025 版合并为 `.1` + `.5`；`GB/T 6988` 只剩 `.1-2024` + `.5-2006`。
- `GB/T 4459.6` 废止后拆成 `4459.8/.9-2009`；`GB/T 18802.1` 改 `18802.11-2020`；`GB/T 9948` 更名为“石化和化工装置用无缝钢管”。
- `openstd` **不收工程建设标准**；GB 55xxx 强规全文免费，GB 50xxx 推荐性需订阅。
- 用 PowerShell 改这个 UTF-8 JSON 必须 `-Encoding UTF8`，否则中文变乱码、`ConvertFrom-Json` 直接报错。
- `docs/STANDARDS.md` 的表格是**生成物**，改数据只改 JSON。

## 交付检查

- [ ] `--audit`：0 fail、0 warn
- [ ] `standards-render.py --check`：文档与 JSON 同步
- [ ] `verify.ps1`：standards 三项 PASS
- [ ] `history` 有日期 + 动作 + 结论
- [ ] 没有一个日期是推算出来的（全部能指到 `source`）

### 触发来源：MCP 首次调用

AutoCAD MCP 服务器在**每天第一次工具调用**时会给返回尾部附一行 `[standards]` 备注：

- `联网正常…请执行日级刷新` → 按本文件 §0 的流程跑；
- `无网络…标记为待刷新` → **不要跑**，当天别再试；`standards.json` 已被写入 `offline_pending=true`，下一个联网日会自动提示“补上”。

同日再次调用不会再出现备注。离线时服务器只记账，抓取仍由你（代理）完成。

### 增量过滤：`--since`

双源（spc「上线」页 / openstd 最新页）抓下来的行通常多于实际新增，用 `--since` 按发布日期裁剪：

```powershell
python scripts/standards-impact.py tmp/today.json --since 2026-07-02 --record
```

`--since` 取 `freshness.last_feed_date`；`--record` 会把水位推进。
