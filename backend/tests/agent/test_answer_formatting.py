from backend.app.agent.runtime import format_user_visible_answer


def test_manual_table_keeps_rows_and_punctuation_inside_cells() -> None:
    table = (
        "| 频率 | 操作 |\n| --- | --- |\n"
        "| 每次任务后 | 清理毛发。检查尘盒。 |\n"
        "| 每周 | 擦拭传感器。 |"
    )
    answer = format_user_visible_answer(f"X9-EDGE 使用说明：\n\n{table}\n\n检查结束。妥善收纳。")
    assert table in answer
    assert "检查结束。\n\n妥善收纳。" in answer
    assert "ZENMOP_TABLE" not in answer
