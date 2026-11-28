# 免责声明 / Disclaimer

> 本文件是对 [LICENSE](LICENSE)（MIT）的补充说明，不改变 MIT 的授权条款。
> 下载、安装、运行或修改本项目，即视为你已阅读、理解并同意以下全部内容；如果不同意，请立即停止使用并删除本项目。
>
> This file supplements the [LICENSE](LICENSE) (MIT) and does not change its terms. By downloading, installing, running, or modifying this project you confirm that you have read, understood, and accepted everything below. If you do not agree, stop using the project and delete it.

---

## 一、非官方项目

- 本项目是**个人开源项目**，由社区维护，**不是 Autodesk 官方产品**，也不是 DeepSeek Harness 官方产品。
- 与 Autodesk 及其关联公司**没有任何隶属、合作、赞助或背书关系**；与 DeepSeek Harness 的维护方同样没有隶属或背书关系。
- 项目名称中出现的 AutoCAD、Autodesk 等字样仅用于**说明兼容性与用途**，相关商标归各自权利人所有。

## 二、你必须具备的前提

- 你需要**自行拥有合法授权的 AutoCAD 2025**（本项目按 AutoCAD 2025 验证，其他版本不保证可用）。
- 你需要自行准备 Python 3（建议 3.10+）、pywin32，以及 Windows 10/11。
- 本项目通过 COM / AutoLISP / ActiveX 自动化**你自己机器上已授权的 AutoCAD**；你仍需遵守 Autodesk 的最终用户许可协议（EULA）以及所在地区的法律。

## 三、风险提示（请务必阅读）

自动化会真实修改你的图纸和文件，以下风险由使用者自行承担：

1. **不可逆的图纸改动。** 本工具会移动、旋转、缩放、镜像、偏移、删除实体，也会改图层、写属性、写表格；`mirror` 带 `erase_source` 时源对象会被删除，AutoCAD 的撤销栈也有限。
2. **批量写入会覆盖文件。** `autocad_headless` 的 `write` 模式默认在副本上运行，但 `inplace=true` 会直接改写原图（仅保留 `.bak-<时间戳>` 备份）；`autocad_edit` 的批量操作同理。
3. **逃生口等于完全信任。** `autocad_run` 可以执行任意 AutoLISP 或命令，等价于把 AutoCAD 的控制权交给调用方；不要把它接到不可信的模型输出或外部输入上。
4. **TRUSTEDPATHS 是安全权衡。** 为了让 AutoLISP 能被 `(load)`，需要把 scratch 目录加入受信任路径——这等于允许任何能写该目录的人在你的 AutoCAD 里执行代码。可以用环境变量 `DSH_ACAD_NO_TRUST=1` 关掉这一行为，代价是部分功能不可用。
5. **可能卡死或丢内容。** COM 调用可能被模态对话框、无响应的 UI 线程阻塞；强行结束 AutoCAD 会丢失未保存的改动。
6. **出图会覆盖文件。** `autocad_plot` 写入同名 PDF 时会覆盖旧文件，不保留历史版本。
7. **工程交付需人工复核。** 本项目只是工具，**不保证**图层、线型、标注、图框、表格符合行业规范或审图要求；用它产出的图纸必须由有资格的人审核后才能交付。

## 四、无担保

本项目按 **MIT 许可「按现状（AS IS）」** 提供，**不附带任何明示或默示的担保**，包括但不限于对适销性、特定用途适用性、正确性、稳定性、无中断、无错误以及不侵犯第三方权利的担保。本项目**不保证**在未来的 AutoCAD 版本、Windows 版本或 DSH 版本上继续可用。

## 五、责任限制

在适用法律允许的最大范围内，**作者及所有贡献者不对因使用或无法使用本项目而产生的任何直接、间接、偶然、特殊、惩罚性或后果性损失承担责任**，包括但不限于：图纸丢失或损坏、返工成本、工期延误、审图不通过、设备或软件损坏、数据恢复费用、以及因违反第三方条款或许可协议而产生的责任。

你使用本项目的风险由你自行承担；是否使用、如何使用、以及在哪些图纸上使用，完全由你决定。

## 六、合规使用

使用本项目时，你应自行确保：

- 不用于侵犯他人著作权、商标权或其他合法权益；
- 不用于绕过软件授权、破解、规避技术保护措施；
- 不用于生成违反所在地法律或行业规范的设计文件；
- 遵守 Autodesk 的相关条款以及你所在组织的内部规范。

## 七、隐私与数据处理

- 本项目**不包含遥测**，默认**不会**向作者或任何第三方服务器发送数据。
- 运行过程中会在本地产生截图、临时图纸、日志（`captures/`、`%LOCALAPPDATA%\dsh-autocad` 等），由你自行保管和清理。
- 图纸本身可能包含敏感信息，请自行确认本地存储与备份策略。

## 八、无技术支持义务

作者不承诺提供技术支持、修复、更新或响应时间。Issue / PR 由维护者视情况处理，不构成任何服务承诺。

## 九、条款变更

本免责声明可能随项目更新而修订，**以仓库中的最新版本为准**。继续使用即视为接受修订后的条款。

---

## English summary

This is a **personal, unofficial open-source project**, **not affiliated with, endorsed by, or sponsored by Autodesk Inc. or the DeepSeek Harness maintainers**. AutoCAD and Autodesk are trademarks of Autodesk, Inc.

You must own a valid AutoCAD 2025 license and comply with Autodesk's EULA and your local laws. The toolkit drives **your own licensed AutoCAD** through COM, AutoLISP and ActiveX.

**Risks you accept:** the tools really modify and delete drawing entities (move/rotate/scale/mirror/offset/erase, layer and table writes); batch writes overwrite files when `inplace=true` (only a `.bak` timestamp copy is kept); `autocad_run` executes arbitrary AutoLISP, which is equivalent to trusting the caller completely; adding the scratch directory to `TRUSTEDPATHS` lets anyone who can write there run code in your AutoCAD (disable with `DSH_ACAD_NO_TRUST=1`); COM calls can hang on modal dialogs and killing AutoCAD loses unsaved work; plotting overwrites existing PDFs; and generated drawings must be reviewed by a qualified person before delivery.

**No warranty. Use at your own risk.** The software is provided "AS IS" under the MIT License. To the maximum extent permitted by law, the authors and contributors accept **no liability** for lost or corrupted drawings, rework, delays, failed reviews, or any other direct or indirect damages.

**No telemetry.** Local screenshots and scratch files are yours to manage; drawings may contain sensitive data.

Use it lawfully: no infringement, no license circumvention, no violation of design standards or local law.
