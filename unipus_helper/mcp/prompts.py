"""内置 MCP Prompts（方案 §5，1c）：把推荐调用顺序写成客户端可直接选用的提示词模板。"""

SOLVE_UNIT = """你在通过 unipus-helper MCP 操作 U 校园课程浏览器，目标：完成{unit}的计分任务。作答来源：{source}。

1. 调 get_session_status；未登录则 list_accounts → login_account（遇验证码请用户到任务栏点开浏览器手动完成）。
2. 不在课程目录时 list_home_courses → open_home_course。
3. scan_course_tasks(unit_filter="{unit_hint}", only_unfinished=true)，挑出计分（is_scored 不为 false）的未完成或低分任务。
4. 逐个任务 start_task_job(task_id, answer_source="{source}")，然后循环 get_job_status(job_id)：
   - state=awaiting_answer：按 request.prompt 的格式要求只输出答案，调用 submit_answer(job_id, request.request_id, 答案)。
     request.context 里 content 为 null 的消息此前已下发；忘了就 get_job_status(job_id, full_context=true)。
     题目附图时会随附图片；还需要看页面可以 screenshot_page（此时只能截图/快照，不能点击）。
   - state=running：继续 get_job_status。
   - state=done：记录 result.outcome 与 result.score；低分或 result 里有 redo_unconfirmed 等诊断时，可
     start_task_job(task_id, redo=true) 再做一次，或 open_task(task_id, redo=true) 后用 screenshot_page(annotate=true)
     + click_ref / fill_ref 视觉救场。
   - state=failed / stopped：看 error_code、hint 与 recent_logs 再决定。
5. 全部结束后汇报一张表：任务、结果、得分。
「我的作业」只会作答到待提交状态，提交必须提醒用户在浏览器里手动完成；不要尝试点击提交。"""

RESCUE_CURRENT_PAGE = """用户停在 U 校园的某个页面上卡住了，请接管当前页面完成作答：

1. get_session_status 确认已登录、看 page_kind；没有任务在运行（有就先 get_job_status 等它或 stop_job）。
2. extract_page_context 读题型、题干、选项和材料；有音视频且需要原文时 transcribe_page_media。
3. screenshot_page(annotate=true) 对照页面，必要时 snapshot_interactive 拿 ref。
4. 用 click_ref 选择选项、fill_ref 填空（每次操作后看返回的 checked / matched），scroll_and_key 翻看页面。
5. 课程页答完可以点提交；「我的作业」作答页的提交会被拦截，答完请提醒用户手动提交。
6. 最后 screenshot_page 确认结果并向用户汇报。"""


def solve_unit_text(unit_hint: str = '', answer_source: str = 'external') -> str:
    source = 'local' if str(answer_source or '').strip().lower() == 'local' else 'external'
    hint = str(unit_hint or '').strip()
    return SOLVE_UNIT.format(unit=f'「{hint}」' if hint else '当前课程', unit_hint=hint.replace('"', ''), source=source)


def register(server) -> None:
    @server.prompt()
    def unipus_solve_unit(unit_hint: str = '', answer_source: str = 'external') -> str:
        """托管完成一个单元的计分任务（默认由你作答：answer_source=external）。"""
        return solve_unit_text(unit_hint, answer_source)

    @server.prompt()
    def unipus_rescue_current_page() -> str:
        """接管用户当前卡住的页面：读题、截图标注、按 ref 点击/填写完成作答。"""
        return RESCUE_CURRENT_PAGE
