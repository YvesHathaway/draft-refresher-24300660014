---
name: demo
description: 在 Kimi Code 中生成两套虚构 ABS 项目、随机新数据和五类旧稿，并在测试者确认后刷整套材料、展示 Word 成果。用户提到完整场景演示、去敏案例、虚构参与方、随机新数据、五类文件刷稿或刷稿成果展示时，应使用本技能。
type: prompt
whenToUse: 用户需要中文全流程刷稿演示、生成模拟旧稿和新数据，或打开演示成果时。
---

# DR 中文完整场景演示

全程使用中文。测试者不需要理解 API、worker、Open XML 或文件哈希；需要解释时，将“修订记录”说明为 Word 中可查看的插入和删除痕迹。

## 一、生成两个虚构案例

1. 确认输出目录。默认使用 `synthetic data/完整场景演示`；目录已存在且非空时，换用带随机种子的新目录，不覆盖已有案例。
2. 运行 `controller/dr.py demo-data 输出目录 --seed 随机种子`。未指定随机种子时由命令自动生成，并在结果中展示。完整模式需要五类真实历史模板，保留原章节、条款、表格和主体内容；真实正文、联系方式、批注、嵌入内容和元数据必须去敏。缺少模板时明确报告，不用简化样张替代。
3. 用中文表格列出两个案例的基础资产类型、五类旧稿数量、段落数、表格数、待更新段落数和数据预览位置。明确说明全部参与方及数值均为虚构，每个案例包含五份完整旧稿。
4. 对每个案例检查 `演示任务.json` 和五份旧稿确实存在。不要仅凭命令成功就宣称去敏通过；若有去敏错误，停止该案例并报告具体文件。

## 二、先展示新数据，再等待确认

1. 询问测试者选择案例A或案例B；没有偏好时先展示案例A，并保留案例B供后续演示。
2. 读取所选案例的 `新数据/更新数据预览.md`，在 Kimi Code 中展示：
   - 发生变化的参与方及“旧名称 → 新名称”；
   - 报告期间变化；
   - 主要财务指标和项目参数的“旧值 → 新值”；
   - 随机种子和 Excel 数据表位置。
3. 告诉测试者：旧稿会保留，更新版将带 Word 修订记录。等待测试者明确表示“继续”“开始刷稿”或同等意思后再执行。测试者要求先看 Excel 时，提供路径或帮助打开。

## 三、执行五类文件刷整套材料

1. 启动本机控制器并检查 `/health`。使用 `controller/dr.py serve`，保持后台运行。通过 `controller/dr.py start 项目名` 创建运行，再调用 `POST /runs/{run_id}/candidates` 创建候选版本，保存真实 run ID 和 candidate ID。
2. 用 `Agent` 调用 `dr-source` 核验来源分类、报告期、单位、原始文件哈希和更新依据，保存 JSON 到 `.dr/agent-results/<run_id>/` 并运行 `controller/dr.py validate-agent-output 输出路径`。
3. 用 `Agent` 调用 `dr-accounting` 复核随机新数据的计算、单位和勾稽关系，保存 JSON 并运行 `controller/dr.py validate-agent-output 输出路径`。
4. 用 `Agent` 调用 `dr-generator` 编排计划说明书、标准条款、监管协议、托管协议和尽调报告五类 agent，分别检查各自条款和更新映射。保存合并 JSON，并运行 `controller/dr.py validate-agent-output 输出路径 --require-families`。
5. 校验通过后，用同一组 run ID 和 candidate ID 执行 `controller/dr.py demo-refresh 案例目录 --output-dir .dr/demo-results/案例编号 --run-id 运行ID --candidate-id 候选ID --export`。只有测试者明确要求每份完成后立即打开时才加 `--open`；`--export` 会把五份新生成的 DOCX 和结果摘要复制到 `~/Downloads/DR更新成果/<日期-时间>/`，内部数据库和清单仍保留在 `.dr`。
3. 将命令进度转成简洁中文：正在处理第几份、文件种类、成功或失败。不要向测试者倾倒原始 JSON。
4. 读取 `案例编号_刷稿结果.md` 和 JSON，核对五份文件的状态、产物状态和修订数量。单份失败时展示错误，同时保留其他已完成成果。
5. 用 `Agent` 调用 `dr-critic` 和 `dr-word-execution` 复核五份成果，分别保存审查 JSON 和执行验证 JSON 到 `.dr/agent-results/<run_id>/`，再运行 `controller/dr.py validate-agent-output 输出路径`。用中文表格展示五份文件的结果和下载目录中的导出路径。只有五份均为已完成、产物为 `VERIFIED`、agent 覆盖完整且校验通过后，才报告“整套材料全部完成”。

## 四、在 Word 中展示成果

1. 询问测试者要打开哪一份；可提供“计划说明书”“尽调报告”或“全部五份”等选择。默认先打开计划说明书，避免一次打开过多窗口。
2. 打开前核对下载目录中的成果文件存在、状态为 `VERIFIED`、SHA-256 与清单一致，再运行 `controller/dr.py open 已导出的成果路径`。不要重新生成文件。
3. 将 `open_requested` 表述为“已请求 Word 打开”。只有真实 Word 检查完成后，才表述为“已在 Word 中验证”。
4. 引导测试者查看 Word 审阅选项卡中的修订，并指出旧稿保持不变。成果打开不代表最终审批或具备正式发行导出资格。

## 五、继续另一个案例或生成新数据

案例A完成后，可沿相同步骤演示案例B。测试者要求在同一套完整旧稿上使用另一组随机数据时，运行 `controller/dr.py demo-variant 案例目录 --seed 新种子`，展示新变体的数据预览并等待确认，再对变体目录执行刷整套材料。原案例、旧稿和既有结果均保留供对照。
