# 用「标准公告」做针对性刷新

思路：**先看官方公告改了什么，再只核被点名的条目**，而不是把 217 条全刷一遍。

## 入口

| 入口 | 用途 |
|---|---|
| `https://cnas.spc.net.cn/cnas/newinfo/bzgglist/0` | **国家标准公告**列表（10 条/页，共 190+ 条）；`/8` 行业标准公告、`/9` 地方标准公告 |
| `https://cnas.spc.net.cn/cnas/newinfo/stdbzgg?id=NNN` | 公告详情，表格列：序号 / 标准编号 / 名称 / **代替标准号** / 发布日期（或实施日期） |
| `https://std.sacinfo.org.cn/gnoc/queryInfo?id=…` | 国标委侧同一公告，表格结构相同 |
| `https://www.sac.gov.cn/xw/tzgg/` | 总局公告正文 + 附件（附件多为 .wps/.pdf，读起来麻烦） |

## 流程（一次针对刷新 ≈ 1–3 分钟）

1. 读公告列表，挑出**发布日期 / 更新日期晚于 `freshness.last_refresh_at`** 的公告（通常每月 1–3 期）。
2. 逐个打开详情，把表格抓成 JSON（只保留台账关心的列）：
   ```json
   {"announcement": "2026年第31号", "rows": [
     {"number": "GB/T 14691-2030", "name": "…", "replaces": "GB/T 14691-1993", "effective": "2031-01-01"}
   ]}
   ```
   存到 `tmp/announce_<期号>.json`。
3. 跑匹配器：
   ```powershell
   python scripts/standards-impact.py tmp/announce_31.json
   ```
   - `[同号]`：公告里的编号与台账同号（例如公告在补修改单）——人工看一眼；
   - `[替代]`：**命中项，必处理**——收新版、旧版进 backlog「已确认不收」；
   - `[同族]`：同系列不同部分——判断是否受影响（如 `GB/T 14691` 改了，`14691.4` 未必动）；
   - 无交集 → `exit 0`，本次**不需要刷新任何条目**。
4. 只核命中项：打开它的官方页确认状态/日期/复审 → 更新 `verified_at`、`next_check`、`reviewed`、`conclusion`、`source`。
5. `python scripts/standards-check.py --mark-refreshed --scope targeted`，并把这一期的行数/命中数写进 `history`。

## 成本对照

| 做法 | 请求数 | 墙钟 | 估算 token |
|---|---|---|---|
| 全量 217 条 | 200+ | ~27 min | 0.6–0.8M |
| **公告针对性刷新（无命中）** | **2–3** | **<1 min** | **~5–10k** |
| 公告针对性刷新（命中 3–5 条） | 6–10 | 1–3 min | ~20–40k |

## 坑

- 公告列表按“更新日期”排序，滞后于实际发布；**以公告正文的“发布日期/实施日期”为准**。
- `GB/Z`（指导性技术文件）不在本台账范围，命中 0 是正常结果。
- 公告里的“代替标准号”可能为空（全新标准）或多列（一次替代多项），解析成列表再匹配。
- 公告只覆盖“新发布/替代”，**不覆盖复审结论变化**；复审信息仍要在详情页看。
- 行业标准（HG/T、SH/T、NB/T）要看 `/8` 那个标签页，国标公告里没有。
- **大公告会被读取工具截断**：508 行的公告一次只到一百多行。处理办法：读工具保存的全文文件再解析，或按标准家族在页面里搜，必要时下附件 PDF。
- `standards-impact.py --record` 会把这一期记进 `freshness.last_announcement` 和 history；**下次从这一期之后接着看**，不要重复扫。
