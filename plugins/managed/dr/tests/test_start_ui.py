from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_start_opens_two_option_chinese_menu_with_random_update_first():
    text = (ROOT / "skills" / "start" / "SKILL.md").read_text(encoding="utf-8")
    assert "AskUserQuestion" in text
    assert text.index("1. **随机生成更新需求更新") < text.index("2. **输入文件更新")
    assert "只提供以下两个选项" in text
    menu = text.split("## 二、", 1)[0]
    assert "3. **" not in menu
    assert "查看或打开已有成果" not in menu
    assert "恢复未完成运行" not in menu
    assert "启动阶段只展示菜单，不启动控制器、不生成数据、不读取或改写 Word" in text
    assert "用户未选择前保持等待" in text
    assert "刷整套材料" in text
    assert "整包刷稿" not in text
    assert "聊天说明要改哪些数据" in text
    assert "analyze-edits" in text
    assert "不得自行猜测未确认的位置" in text
    assert "直接更新、派生更新、待确认会计影响、中文表述检查" in text
    assert "未完成关联分析，不得提交 Word 任务" in text
    assert "中文表述影响检查" in text
    assert "位置、原文、建议修改、结论、原因" in text
    assert "建议保留" in text
    assert "本次数据更新未识别到受影响的中文事实表述" in text
    assert "分别确认直接更新、派生更新、会计影响和文字建议" in text
    assert "不修改表述，只更新数据" in text
    assert "必要性" not in text
    assert "Agent" in text and "subagent_type" in text
    assert "dr-accounting" in text
    assert "dr-critic" in text
    assert "dr-generator" not in text
    assert "计划说明书" in text and "标准条款" in text and "监管协议" in text and "托管协议" in text and "尽调报告" in text
    assert "validate-agent-output" in text
    assert "export-artifact" in text
    assert "~/Downloads/DR更新成果/<日期-时间>/" in text
    assert "内部数据库和清单仍保留在项目 `.dr` 中" in text


def test_evo_requires_confirmation_and_verification_before_release():
    text = (ROOT / "skills" / "evo" / "SKILL.md").read_text(encoding="utf-8")
    assert "请告诉我希望改进的地方" in text
    assert "等待明确确认" in text
    assert "完整 Python 回归测试" in text
    assert "用户同意采用后" in text
    assert "用户不采用时保留基线" in text


def test_demo_ui_uses_requested_materials_terminology():
    start = (ROOT / "skills" / "start" / "SKILL.md").read_text(encoding="utf-8")
    demo = (ROOT / "skills" / "demo" / "SKILL.md").read_text(encoding="utf-8")
    runner = (ROOT / "source" / "dr_controller" / "demo_runner.py").read_text(encoding="utf-8")
    assert "整包刷稿" not in start + demo + runner
    assert "刷整套材料" in start
    assert "整套材料更新结果" in runner
