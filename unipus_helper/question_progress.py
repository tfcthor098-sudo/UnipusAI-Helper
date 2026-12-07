from __future__ import annotations


COVERAGE_NOTE = "只显示本次运行识别到的题目；未读取的页面或题目不计入。"


class QuestionProgress:
    """Publish one consistent, read-only-by-convention snapshot for the workbench."""

    def __init__(self, task):
        self.task = task
        self.rows = {}
        self.notes = []
        self.submitted_locations = set()
        self.publish()

    def publish(self):
        self.task["_question_progress"] = (
            [dict(row) for row in self.rows.values()], " ".join([COVERAGE_NOTE, *self.notes])
        )

    def register(self, questions, location, coverage=None):
        keys = []
        for index, question in enumerate(questions, 1):
            key = (location, index)
            keys.append(key)
            if key not in self.rows:
                number = getattr(question, "number", None) or index
                text = " ".join((getattr(question, "text", "") or "").split())
                self.rows[key] = {
                    "label": f"{location} · 第 {number} 题" if location else f"第 {number} 题",
                    "text": text if len(text) <= 180 else text[:179] + "…",
                    "status": "pending",
                    "detail": "本次尚未确认填写",
                }
        if coverage and coverage not in self.notes:
            self.notes.append(coverage)
        self.publish()
        return keys

    def set_pending_reason(self, keys, detail):
        changed = False
        for key in keys:
            row = self.rows.get(key)
            if row and row["status"] == "pending":
                row["detail"] = detail
                changed = True
        if changed:
            self.publish()

    def set_status(self, key, status, detail=""):
        if key not in self.rows:
            return
        self.rows[key].update(status=status, detail=detail)
        self.publish()

    def add_note(self, detail):
        if detail and detail not in self.notes:
            self.notes.append(detail)
            self.publish()
