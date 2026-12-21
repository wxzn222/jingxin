# 审查口径任务交付记录

仅修改指定副本的开发源码，未改原开发/运行目录，未调用真实模型。

## 变更

- `segment.py`：文件名或正文标题命中公司简介、企业简介、企业介绍、公司介绍、产品说明、产品介绍等时识别为 product_description，达到材料识别阈值；简介标题和产品说明之间不再报命名冲突。标题分段同步识别。保留目录、自评表、真实营业执照保护。
- `review.py`：相同口径计入 body_content_verified；已达到现有 substantial 门槛的 AUDIT_SUBSTITUTES 保留 substitute/substituted_by/note 事实，不再仅因替代转人工，也不进入 conclusion.substituted_items。未修改替代类型范围或 substantial 门槛。独立主体问题沿用原检查。
- `checklist.py`：已接受财务替代显示“已提供”。
- `manual_recheck.py`：仅有 substitute 不再触发原件复核；独立 SUBJECT_UNRESOLVED 等仍触发。
- `missing_recheck.py`、`return_recheck.py`：模型提示同步简介标题口径，保留目录、自评表与真实执照边界。
- `review.WORD_INCOMPLETE_HINT` 统一为“该 Word 文件无法完整读取，请人工打开原文件，核对其中的材料内容。”，结论中的转换警告使用此常量。
- 规则版本提升 formal-rules-2026-24，模型复核缓存版本分别提升 manual-recheck-v4、missing-recheck-v6、return-original-v3-profile-titles，防止旧结论复用。

## 测试证据

Python：`D:\形式审查智能体-V1.7-开发更新\python\python.exe`

命令均在本开发源码目录执行：`python -m unittest discover -s tests -p <测试文件>`。

- 新增 test_updated_rules.py：先运行得到 15 个预期断言失败；文件名 body 验证扩展先断言失败，再实现。最终 8 tests / OK（六种标题的正文/文件名子案例、真实执照、目录和自评表、标题和文件名验证、替代无人工与独立主体人工、Word 常量）。
- test_required_routes.py：7 tests / OK。
- test_return_recheck.py：9 tests / OK。
- test_financial_substitution.py：3 tests，2 个子案例失败均发生在 report.manual_items 仍将 substitute 视作人工项；非本人所有权文件，待主代理联动。未修改已有测试。
- test_review_clarity.py：8 tests，3 通过，5 errors 全为缺少 `ROOT/形式审查智能体-V1.7/工作区/cache/docs_raw.json` 的 FileNotFoundError；未创建或复制真实企业数据。

## 主代理联动点

- report.manual_items：删除仅因 substitute 产生的人工理由，保留独立主体、不可读等问题；审计替代事实可正常展示，但不能自动变成人工事项。
- report.py、run_review.py：所有 Word 不完整可见文案引用 `precheck.review.WORD_INCOMPLETE_HINT`；卡片不能因为财务替代 note 再添加“需人工复核”。
- 联动后重跑 test_financial_substitution.py 与 test_human_manual_wording.py；全部整批缓存应使用已提升的 review.RULE_VERSION。

## 多材料容器补查

- `_head_scores` 已在本任务首轮同步公司简介/产品介绍标题为 product_description 强标题信号，本次新增真正调用 `segment_pages` 的合成三页容器测试验证：创新型中小企业自评表页、真实营业执照页、独立四字公司简介/产品介绍页，最终分别保留 self_assessment、business_license、product_description，自评范围保护仍生效。
- 补查发现“产品介绍材料目录”“公司简介提交要求”“企业介绍材料清单”等相似标题仍可能命中简介例外；先新增测试观察失败，后在标题候选层排除目录、清单、提交/填报要求和申报指南。排除仅针对标题候选，不会因为公司简介正文提到荣誉清单而阻止合法标题识别（该回归先失败再修复）。
- 最终 test_updated_rules.py：11 tests / OK。
- 联动后 test_financial_substitution.py：3 tests / OK；test_required_routes.py：7 tests / OK；test_return_recheck.py：9 tests / OK。均未调用真实模型。
