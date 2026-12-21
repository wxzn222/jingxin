# 跨层集成代码审查

审查范围：七项更新实施计划、docs/review.diff，以及当前 app 源码（包括尚未进入 diff 的识别子进程更新）。只做静态代码审查，未重跑测试，未修改程序文件。以下行号为审查时版本；主代理正在并行修复。

## 发现

1. **P1：接收失败可能导致整家漏审，甚至复用上一批材料。** `app/ingest.py:353-355` 捕获顶层 ZIP 解包异常后直接返回，没有为对应企业登记失败任务；`145-155` 对坏条目/内层 ZIP 也只有日志。若甲企业有效、乙企业 ZIP 损坏，docs 只包含甲，后续 batch_state 认为全部任务完成，乙没有失败行或补审按钮。若新批全部 ZIP 损坏，`470-473` 会复用旧 docs_raw，产生上一批材料的新结果。须把可归属的错误登记到该企业，无法归属的整体接收失败中止流程；坏条目/内层包也不能静默漏掉。已即时通知主代理，主代理确认正在修复。

2. **P2：旧批次补审会混入后来批次聚类提示。** `app/report.py:1260-1261` 无论是否读取了历史 batch_state，仍从共享 cache/cluster_notes.json 取提示，随后 `1272` 写入旧批次看板。先运行 A（部分失败），再运行 B（有主体归属提示），最后补审 A，就会把 B 企业名和问题写进 A 的成果，同时丢失 A 原有提示。应在批次创建时一同快照 cluster_notes，重生成报表时只使用该批快照。

3. **P2：识别阶段把 unsupported 页当作成功，绕过单家失败隔离。** `app/precheck/company_worker.py:26-29` 只检查 src=error，但 `app/ingest.py:33` 接收 bmp/tif/tiff，而 `app/precheck/textract.py:291-309` 的提取器表没有这些类型，返回 src=unsupported 空页。因此这类实际未读取的材料会被统计为识别成功，并进入正式缺件判断，企业不进入失败补审路径。应与 textract._valid_pages 的拒绝规则一致，拒绝 unsupported/none，或实现对应图片读取器。

## 已检查而未发现新的阻断问题

- 子进程有 1800 秒执行上限；结果按 task_id 和企业名双向校验。
- 单家成功及时落盘，补审仅选择非 completed 企业；失败占位不进入正式 handoff/_all.json；partial 不写整批完成缓存。
- server/UI 补审接口保留批次路径和企业参数，已有成功交接包不会被补审选择器重跑。
- 资料页枚举当前 handoff 的 file_index，不扫描共享解包目录；缺页码文件仍保留链接，PDF 有页码时传入 #page。
- Excel 顺序使用同一 order_companies；报告优先使用批次名单快照。
- 财务替代集合与份量判断未扩大，独立主体问题仍保留；简介标题检测仍有自评/目录/营业执照保护。

以上不表示未经执行的路径已经通过测试；验证由主代理进行。

## 修复后复查（2026-11-06）

- 原问题 1 的坏 ZIP 路径已修复：顶层异常、坏条目/内层包和无可读取材料均产生 ingest_error 企业任务，manifest v2 保存错误；失败任务不再静默消失。没有重新运行测试。
- 原问题 2 已修复：run_review 初建批次保存 cluster_notes，report 优先读取该批状态快照。
- 原问题 3 的失败检查已修复：company_worker 拒绝 error/unsupported/none，并增加 BMP/TIF/TIFF 提取映射。
- 旧 .doc 预览仅接受 Office 导出结果，无可用结果时走统一提示并保留 Word 原件入口；未发现新的阻断问题。

### 修复引入的待处理问题

**P2：多页 TIFF 仅读取首帧却报告成功。** 新增 `app/precheck/textract.py:294` 把 tif/tiff 映射到 `_extract_image`，但该函数 `216-224` 只对 `Image.open(path).convert("RGB")` 执行一次 OCR，固定返回 page=1。常见多页扫描 TIFF 的第 2 页及之后被无声忽略，company_worker 判断其成功，之后可能将实际已提供的材料判成缺件。应逐帧生成页记录，或者明确拒绝多帧并进入未完成路径。已立即通知主代理。

## 最终修复复查

- 多页 TIFF 问题已修复：`textract._extract_image` 使用 n_frames 和 seek(i) 逐帧 OCR，并返回连续的 1-based 页码。任一帧提取异常由现有错误页机制传递到企业失败隔离，不会返回已完成的前半文件。
- `company_worker.run` 仅在正式 review 分支对 handoff 做 jsonschema.validate，校验成功才写 result.json。单企业契约不合格以子进程非零返回进入该企业失败记录，prebuild 简化结果不误用正式契约校验。
- 这两处最新实现未发现新的重要问题。原审查发现均已有对应代码修复。此次为静态复核，测试执行结果由主代理记录，本审查未重复运行测试。

## 最终补审上下文复查

已确认连续补审修复：源包临时缺失及未匹配占位均保留 source_archive_company/source_companies；后续恢复时 forced 与原 source_company 集合用于重新匹配，覆盖共享 ZIP 与执照改名场景。当前未发现新的重要问题。
