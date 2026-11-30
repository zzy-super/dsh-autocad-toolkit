# 全量复核：分批与提示词

## 为什么分批

`std.samr.gov.cn` 有 WAF，连续约 15 次请求后整段 403；单代理串行跑 200+ 条会在中途被封。
按 30–40 条一批、6 批并行，每批控制在 15 次左右的详情页请求，实测可跑完 217 条。

## 步骤

1. 切批（在仓库根目录）：
   ```python
   import json, pathlib
   reg = json.loads(pathlib.Path("docs/standards.json").read_text(encoding="utf-8"))
   st = reg["standards"]; k = 6; size = (len(st) + k - 1) // k
   for i in range(k):
       chunk = st[i*size:(i+1)*size]
       out = [{"number": s["number"], "title": s["title"], "source": s.get("source"),
               "reviewed": s.get("reviewed"), "conclusion": s.get("conclusion")} for s in chunk]
       pathlib.Path(f"tmp/batch_{i+1}.json").write_text(
           json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
   ```
2. 每批起一个子代理，提示词用下面模板（把 N 换成批号、把限制写死）。
3. 回收 `tmp/verify_N.json`，只合并 `status / reviewed / conclusion / replaced_by`，其余字段不动。
4. `python scripts/standards-render.py` → `python scripts/standards-check.py --audit`。

## 子代理提示词模板

```text
你是标准状态复核员。任务：对 NN 条中国标准做“现行/被替代”复核，结果写入 JSON。

**输入**：读 <绝对路径>\tmp\batch_N.json（number / title / source / reviewed / conclusion）。

**每条确认**
1. 是否现行：官方页面出现「当前标准 <标准号> 现行」→ status="现行"；
   出现废止/被替代 → status="被废止"，replaced_by 写替代者。
2. 复审信息：页面若有「上次复审日期 / 上次复审结论」，原样抄进 reviewed / conclusion；没有就 null。
3. 「全部代替标准」是“它代替了谁”，不要当成被替代。

**取证（严格）**
- 只用官方/标准书店页面：std.samr.gov.cn 详情页、openstd.samr.gov.cn、ndls.cnis.ac.cn、
  ndls.org.cn、www.spc.org.cn、csres.com；HG/T、NB/T 用 hbba.sacinfo.org.cn；TSG 用 www.samr.gov.cn。
- std.samr 状态页顶部「发布于 / 实施于 / 废止」里的“废止”是时间轴节点，带日期才算废止。
- 不要猜。读不到就 status="待核"，note 写清查了哪些页面。每条必须有 source。

**输出**：写到 <绝对路径>\tmp\verify_N.json：
{"results":[{"number","status","reviewed","conclusion","replaced_by","source","note"}]}
完成后只回复一行：`N done: ok=A, replaced=B, unknown=C`。
```

## 合并脚本要点

```python
for num, row in found.items():
    s = by[num]
    if row["status"] == "现行":
        if row.get("reviewed") and not s.get("reviewed"):
            s["reviewed"], s["conclusion"] = row["reviewed"], row.get("conclusion")
    elif row["status"] == "被废止":
        obsolete.append((num, row.get("replaced_by")))   # 人工处理：删旧、收新
    else:
        s["note"] = (s.get("note") or "") + "；复核未取到状态"
```

合并后必须看两件事：**obsolete 列表**（要删除并收替代者）和**待核列表**（要重试或标注）。

## 复核后写回文档

- `docs/STANDARDS.md` 的「全量复核记录」补一节：日期、条数、回填数、发现、方法限制；
- `docs/standards.json` 的 `history` 追加一条；
- 复审结论为“修订”的条目把 `next_check` 提前到 6 个月。
