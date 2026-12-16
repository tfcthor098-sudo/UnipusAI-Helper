"""PromptBuilder：按题型组织发给模型的提示词。

拆分第 2 步从 UnipusAI_Helper.py 原样搬入。
"""
import re
from typing import Callable, Dict, List, Optional

from selenium.webdriver.common.by import By

from unipus_helper.question_models import Question, QuestionType
from unipus_helper.text_rules import (
    CJK_CHAR_PATTERN, EXPRESSION_BANK_HINTS, PARTIAL_TRANSLATION_BLANK_PATTERN, blank_cjk_hints,
    extract_cjk_hints, is_expression_bank_question, partial_translation_blanks,
    PARTIAL_TRANSLATION_DIRECTION_PATTERN, link_label,
)
from unipus_helper.vocabulary import VocabularyStore
from unipus_helper.writing_rules import WritingRequirement, question_writing_requirement


class PromptBuilder:

    def __init__(self, ai_client, vocab_store: Optional["VocabularyStore"] = None):
        self.ai_client = ai_client
        self.vocab_store = vocab_store

    def build(self, questions: List[Question], global_directions: str = "") -> str:
        lines = []

        if len(self.ai_client.accumulated_passages) > 1:
            lines.append(f"【注意】本章节共有 {len(self.ai_client.accumulated_passages)} 份材料/音频转写，请根据问题判断使用哪份。")
            lines.append("")

        effective_directions = global_directions
        if not effective_directions and questions:
            effective_directions = questions[0].directions

        if effective_directions:
            lines.append(f"【题目指示】{effective_directions}")
            lines.append("")

        lines.extend(self._vocabulary_block(questions, effective_directions))

        type_counts = {}
        for q in questions:
            type_counts[q.q_type] = type_counts.get(q.q_type, 0) + 1

        if QuestionType.VOCABULARY_TEST in type_counts:
            lines.extend(self._vocabulary_test_hints())

        if QuestionType.BANKED_CLOZE in type_counts:
            lines.extend(self._banked_cloze_hints())

        text_question_count = type_counts.get(QuestionType.TEXT, 0)
        writing_count = 0
        for q in questions:
            if q.q_type == QuestionType.TEXT:
                text_lines = self._build_text(
                    q, effective_directions, multi_text=text_question_count > 1
                )
                if text_lines and '【写作题】' in text_lines[0]:
                    writing_count += 1
                lines.extend(text_lines)
            else:
                builder_method = self._get_builder_method(q.q_type)
                lines.extend(builder_method(q))

        objective_types = {
            QuestionType.SINGLE_CHOICE, QuestionType.MULTIPLE_CHOICE,
            QuestionType.LISTENING_CHOICE, QuestionType.VIDEO_CHOICE,
            QuestionType.TRUE_FALSE, QuestionType.SORTING,
            QuestionType.FILL_IN, QuestionType.LISTENING_FILL_IN,
        }
        if any(q.q_type in objective_types for q in questions):
            lines.append("【核对要求】作答前逐题回到材料原文核对：选择题排除与原文矛盾的选项；"
                         "填空题逐空定位原句并抄写缺失词，不要添加修饰词，"
                         "排序题按各选项在原文中首次出现的先后排列。")
            lines.append("")

        lines.extend(self._format_instructions(type_counts, writing_count=writing_count))

        return '\n'.join(lines)

    def _needs_vocabulary(self, questions: List[Question]) -> bool:
        for q in questions:
            if q.q_type == QuestionType.RECORD:
                return True
            if q.q_type in (QuestionType.FILL_IN, QuestionType.TEXT,
                            QuestionType.BANKED_CLOZE, QuestionType.MY_VOICE_TEXT):
                if extract_cjk_hints(q.text or '') or CJK_CHAR_PATTERN.search(q.text or ''):
                    return True
        return False

    def _vocabulary_block(self, questions: List[Question], directions: str = "") -> List[str]:
        if not self.vocab_store or not len(self.vocab_store):
            return []
        non_writing = []
        has_writing = False
        for q in questions:
            if q.q_type == QuestionType.TEXT and question_writing_requirement(q, directions) is not None:
                has_writing = True
            else:
                non_writing.append(q)
        if self._needs_vocabulary(non_writing):
            lines = ["【Vocabulary 对照表（来自本单元 Vocabulary 页，填空/口语稿的用词以它为准）】"]
            lines.extend(self.vocab_store.prompt_lines())
            lines.append("【要求】中文括注的空位若在下表里出现，用词必须取自表里的英文写法，不要自己意译或换同义词。")
            lines.append("【词形】词形由你按句子语法判断——该用 -ing / -ed / 复数 / 首字母大写时就改，"
                         "但词干必须与表里一致；改完要保证整句读起来通顺。")
            lines.append("")
            return lines
        if has_writing:
            lines = ["【本单元参考词汇（仅供自然选用）】"]
            lines.extend(self.vocab_store.prompt_lines(20))
            lines.append("【说明】仅在语义和语域自然贴合时融入 2-4 个上述表达；不要为了塞词牺牲句子通顺度，不贴合就不用。")
            lines.append("")
            return lines
        return []

    def _vocabulary_test_hints(self) -> List[str]:
        return [
            "【重要提示】这是词汇测试题，包含以下类型：",
            "- 类型A（英文→中文）：题干是英文单词，选项是中文释义",
            "- 类型B（中文→英文）：题干是中文释义，选项是英文单词",
            "- 类型C（语境填空）：题干是英文句子，选项是单词填入",
            "请仔细分析每道题的具体类型，选择最准确的答案。\n"
        ]

    def _banked_cloze_hints(self) -> List[str]:
        return [
            "【重要提示】这是选词填空题，请从给定的单词/短语列表中选择最合适的填入空白处。\n",
            "【格式要求】只需返回答案本身，不要添加括号注释、不要解释、不要变形说明！",
            "【词形】若 Directions 要求 Change the form where necessary，答案必须是变形后的形式，不是词库原样。"
        ]

    def _get_builder_method(self, q_type: QuestionType) -> Callable[[Question], List[str]]:
        builders = {
            QuestionType.VOCABULARY_TEST: self._build_vocab_test,
            QuestionType.BANKED_CLOZE: self._build_banked_cloze,
            QuestionType.DROPDOWN_SELECT: self._build_dropdown_select,
            QuestionType.SINGLE_CHOICE: self._build_single_choice,
            QuestionType.MULTIPLE_CHOICE: self._build_multiple_choice,
            QuestionType.TRUE_FALSE: self._build_true_false,
            QuestionType.SORTING: self._build_sorting,
            QuestionType.FILL_IN: self._build_fill_in,
            QuestionType.TEXT: self._build_text,
            QuestionType.MY_VOICE_TEXT: self._build_my_voice_text,
            QuestionType.VIDEO: lambda q: [],
            QuestionType.VOCABULARY_FLASHCARD: lambda q: [],
            QuestionType.LISTENING_FILL_IN: self._build_listening_fill_in,
            QuestionType.LISTENING_CHOICE: self._build_listening_choice,
            QuestionType.VIDEO_CHOICE: self._build_video_choice,
            QuestionType.MATCHING: self._build_matching,
            QuestionType.PARAGRAPH_MATCH: self._build_paragraph_match,
            QuestionType.LINK_MATCH: self._build_link_match,
        }
        return builders.get(q_type, self._build_unknown)

    def _build_link_match(self, q: Question) -> List[str]:
        prompts = [item for item in q.link_items if item.get('side') == 'right']
        lines = [
            f"{q.number}. 【连线匹配】把每个提示和它对应的选项连起来",
            "   提示:",
        ]
        for index, item in enumerate(prompts):
            label = link_label(item.get('text', ''), number=True)
            lines.append(f"     {index + 1}. {label}")
        lines.append("   选项:")
        for opt in q.options:
            lines.append(f"     {opt.letter}. {opt.text}")
        lines.extend([
            "   请判断每个提示对应哪个选项（同一选项不应重复使用），",
            f"   只返回 {{提示序号}}.{{选项字母}}，例如 1.D 2.C 3.A 4.B（共 {len(prompts)} 组）",
            "",
        ])
        return lines

    def _build_matching(self, q: Question) -> List[str]:
        letters = q.banked_options or [opt.letter for opt in q.options]
        lines = [
            f"{q.number}. 【匹配题】把陈述和人物字母配对",
            "   本题的空里只需要填一个字母，不要写单词或句子。",
            f"   可选字母: {' / '.join(letters)}",
        ]
        for item in q.banked_blanks:
            lines.append(f"   空{item['index'] + 1}: {item.get('statement', '')}")
        lines.extend([
            "   请根据音频/视频转写判断每个人说了哪一句，",
            f"   只返回 {{空号}}.{{字母}}，例如 1.A 2.C（共 {len(q.banked_blanks)} 个空）",
            "   同一个字母可以在不同题里重复使用，但如果人数与陈述数相同则不要重复。",
            "",
        ])
        return lines

    def _build_paragraph_match(self, q: Question) -> List[str]:
        letters = q.banked_options or list("ABCDEFGHIJKLMNO")
        lines = [
            f"{q.number}. 【段落信息匹配】阅读带字母的段落，判断每条陈述出自哪一段",
            f"   可选段落字母: {' '.join(letters)}",
            "   【阅读材料】",
            (q.text or "")[:12000],
            "",
            "   【陈述】",
        ]
        for item in q.banked_blanks:
            lines.append(f"   {item['index'] + 1}. {item.get('statement', '')}")
        lines.extend([
            "",
            "   要求：每条陈述只填一个段落字母，不要写单词或句子；同一个段落可以被多条陈述重复选用。",
            f"   只返回 空号.字母，例如 1.{letters[0]} 2.{letters[-1]}（共 {len(q.banked_blanks)} 个空）",
            "",
        ])
        return lines

    def _build_sorting(self, q: Question) -> List[str]:
        lines = [
            f"{q.number}. 【排序题】{q.text}",
            "   请先在材料/转写中定位每个选项的原句，再按原句首次出现的先后排序。",
            "   不要按常识、重要性或选项当前顺序排列。",
        ]
        for opt in q.options:
            lines.append(f"   {opt.letter}. {opt.text}")
        lines.append("")
        lines.append("   要求：只返回排序后的选项字母，格式如：B E A D C F")
        lines.append("")
        return lines

    def _build_video_choice(self, q: Question) -> List[str]:
        lines = [
            f"{q.number}. 【视频选择题】{q.text}",
            "   请根据前面提供的视频转写内容选择最佳答案。",
        ]
        for opt in q.options:
            lines.append(f"   {opt.letter}. {opt.text}")
        lines.append("")
        return lines

    def _build_listening_choice(self, q: Question) -> List[str]:
        lines = [
            f"{q.number}. 【听力选择题】{q.text}",
            "   请结合前面提供的音频转写内容和题干、选项中的图片信息选择最佳答案。",
        ]
        for opt in q.options:
            lines.append(f"   {opt.letter}. {opt.text}")
        lines.append("")
        return lines

    def _build_listening_fill_in(self, q: Question) -> List[str]:
        media_label = "视频填空题" if any(kw in (q.directions or "").lower() for kw in ['watch', 'video', 'clip', 'view']) else "听力填空题"
        lines = [
            f"{q.number}. 【{media_label}】",
            f"{q.text}",
            "",
            "【答题要求】",
            "1. 这是一个音频/视频理解题，请同时根据转写内容和每个空的左右上下文作答",
            "2. 答案优先照抄转写原文里的片段，取刚好能填进空的最短片段，保留原文的冠词、介词、数字和单位写法，"
            "不要同义改写或概括",
            "3. 每空只填写缺失部分，不要重复空格左边或右边已经出现的词",
            "4. 如果左边已有 be going to / I'm going to / we're 等结构，答案要能直接拼进原句并保持语法通顺",
            "5. 表格或列表题可参考行标题、列标题判断该空该填哪一类信息；同一个信息有几种说法时，"
            "选最具体、最贴合标题的那一种",
            "6. 答案形态要与空位一致：行标题本身已经表达的含义（如长度、宽度、时长）不要在答案里再写一遍；"
            "同一信息有形容词和名词两种写法时，选能直接嵌进整行的那一种",
            "7. 不要填整句，不要串用其他空的答案",
            ""
        ]

        for blank in q.banked_blanks:
            lines.append(f"   空{blank['index'] + 1}: {blank['sentence']}")
            if blank.get('label'):
                lines.append(f"      行标题: {blank['label']}")
            if blank.get('left_context') or blank.get('right_context'):
                lines.append(f"      左侧: {blank.get('left_context', '')}")
                lines.append(f"      右侧: {blank.get('right_context', '')}")

        lines.append("")
        return lines

    def _build_vocab_test(self, q: Question) -> List[str]:
        lines = [f"{q.number}. 【词汇题】{q.text}"]
        text_clean = re.sub(r"^\d+[.、)\]]\s*", "", q.text).strip()

        if bool(re.match(r"^[a-zA-Z\-]+$", text_clean)) and len(text_clean) <= 20:
            lines.append("   → 选择该英文单词的正确中文释义")
        elif bool(re.search(r"[\u4e00-\u9fff]", text_clean)):
            lines.append("   → 选择该中文释义对应的正确英文表达")
        elif "_" in text_clean or len(text_clean) > 50:
            lines.append("   → 根据句子语境选择最合适的单词")

        for opt in q.options:
            lines.append(f"   {opt.letter}. {opt.text}")
        lines.append("")
        return lines

    def _build_banked_cloze(self, q: Question) -> List[str]:
        is_phrase = q.is_phrase_mode
        lines = [
            f"{q.number}. 【选词填空】请从以下选项中选择最合适的{'短语' if is_phrase else '单词'}填入空白处：",
            f"   可选{'短语' if is_phrase else '单词'}: {', '.join(q.banked_options)}",
        ]
        material = ""
        for line in (q.text or "").splitlines():
            if line.startswith("【全文】"):
                material = line[len("【全文】"):].strip()
                break
        if material:
            lines.append(f"   全文: {material[:2600]}")
        lines.append("   注意：题干里的词库一般每个词只能用一次，且必须按语法改变词形。")
        if (q.directions or '').strip():
            lines.append(f"   Directions: {q.directions.strip()[:400]}")
        if is_expression_bank_question(q):
            lines.extend(EXPRESSION_BANK_HINTS)

        if is_phrase:
            lines.extend([
                "注意：这是短语填空！请填写完整短语（如 'in advance' 而不是 'advance'）。",
                "必要时需要改变短语的形式（如时态、单复数等）。",
            ])
        else:
            lines.extend([
                " 注意：必要时需要改变单词形式（如时态、单复数等）。",
            ])

        lines.append("")

        for i, blank in enumerate(q.banked_blanks, 1):
            # 分批作答时 banked_blanks 是原题的一段，空号要用原题编号（index 从 0 起），和「本批第 9-10 空」一致。
            blank_no = blank['index'] + 1 if isinstance(blank.get('index'), int) else i
            context = blank['context'][:400] + "..." if len(blank['context']) > 400 else blank['context']
            context = re.sub(r'<[^>]+>', '', context)
            lines.append(f"   空{blank_no}: {context}")

        lines.append("")
        lines.append("   要求：")

        if is_phrase:
            lines.append("1. 必须填写完整短语（不要只填部分）")
            lines.append("2. 按顺序给出答案，格式：1.in advance 2.make the most of ...")
        else:
            lines.append("1. 按顺序给出答案，格式：1.word1 2.word2 ...")

        lines.append("")
        return lines

    def _build_single_choice(self, q: Question) -> List[str]:
        lines = [f"{q.number}. 【单选】{q.text}"]
        for opt in q.options:
            lines.append(f" {opt.letter}. {opt.text}")
        lines.append("")
        return lines

    def _build_multiple_choice(self, q: Question) -> List[str]:
        lines = [f"{q.number}. 【多选】{q.text}", "   （注意：本题有多个正确答案）"]
        has_option_images = False
        elements = [getattr(q, 'element', None)]
        elements.extend(getattr(opt, 'element', None) for opt in q.options)
        for element in elements:
            try:
                if element and element.find_elements(By.CSS_SELECTOR, 'img[src], img[data-src]'):
                    has_option_images = True
                    break
            except Exception:
                continue
        for opt in q.options:
            lines.append(f"   {opt.letter}. {opt.text}")
        if has_option_images:
            lines.append("   图片选项必须核对图片人物与听力中的说话者是否对应，包括 he/she；不能只因活动关键词出现在转写中就选该项。")
        lines.append("")
        return lines

    def _build_true_false(self, q: Question) -> List[str]:
        lines = [
            f"{q.number}. 【判断】{q.text}",
            "   请根据材料/音频/视频内容判断正误，只回答 T（正确）或 F（错误）。",
            "",
        ]
        return lines

    def _build_fill_in(self, q: Question) -> List[str]:
        lines = [f"{q.number}. 【填空】{q.text}"]
        if len(q.inputs) > 1:
            lines.append(f"   （共 {len(q.inputs)} 个空）")
        if is_expression_bank_question(q):
            lines.extend(EXPRESSION_BANK_HINTS)
        if q.banked_options:
            lines.append(f"   可选词: {', '.join(q.banked_options)}")
            lines.append("   （只能从可选词中选择；必要时改变词形：单复数/时态/词性/派生词）")
            lines.append("   （若空位位于句子开头，首字母必须大写，否则会扣分）")
        hints = [b for b in q.banked_blanks if b.get('hint')]
        contexts = [b for b in q.banked_blanks if b.get('context')]

        cjk_hints = blank_cjk_hints(q)
        vocab_hits = []
        if cjk_hints and self.vocab_store:
            for i, hint in enumerate(cjk_hints):
                english = self.vocab_store.lookup(hint)
                if english:
                    vocab_hits.append(f"     空{i + 1}: {hint} → {english}")
        if vocab_hits:
            lines.append("   中文括注对应 Vocabulary 里的原词（用词以它为准）:")
            lines.extend(vocab_hits)
            lines.append("   （词形按句子语法自行判断：该用 -ing / -ed / 复数 / 首字母大写时就改，词干不要换词）")
        elif cjk_hints:
            lines.append("   中文括注提示:")
            lines.extend(f"     空{i + 1}: {hint}" for i, hint in enumerate(cjk_hints))
            lines.append("   （答案是从本单元 Vocabulary 学过的英文表达，请用教材里的固定搭配）")

        if hints:
            lines.append("   已给出的字母（题干已印在输入框外面，答案请给完整单词，程序会自动去掉这部分）:")
            lines.append("   优先使用上下文里 Learning 页出现的搭配词汇，不要换成同前缀的其它词；按当前句子语法调整单复数、时态等词形。")
            for item in hints:
                line = f"     空{item['index'] + 1}: 已给出 {item['hint']}"
                candidates = item.get('candidates') or []
                if candidates:
                    line += f"；课文里以它开头的词: {', '.join(candidates)}"
                lines.append(line)
        if contexts:
            lines.append("   上下文（只给空位附近的一小段）:")
            for item in contexts:
                line = f"     空{item['index'] + 1}: {item['context'][:140]}"
                right = (item.get('right_context') or '').strip()
                if right:
                    line += f"  ___  {right[:80]}"
                lines.append(line)
        lines.append("")
        return lines

    def _build_text(self, q: Question, directions: str = "", *, multi_text: bool = False) -> List[str]:
        lines = [f"{q.number}. 【简答题】{q.text}"]
        if len(q.inputs) > 1:
            lines.append(f"   （共 {len(q.inputs)} 小题）")
        combined_dir = f"{q.directions or ''}\n{directions or ''}"
        q_text = q.text or ''
        dir_to_en = bool(re.search(r'into\s+english|(?:翻?译[成为]|汉译|中译)英[文语]?', combined_dir, re.I))
        dir_to_zh = bool(re.search(r'into\s+chinese|(?:翻?译[成为]|英译)[中汉][文语]?', combined_dir, re.I))

        target_lang = ''
        if dir_to_en and not dir_to_zh:
            target_lang = 'en'
        elif dir_to_zh and not dir_to_en:
            target_lang = 'zh'
        else:
            if re.search(r'(?:翻?译[成为]|汉译|中译)英[文语]?', q_text):
                target_lang = 'en'
            elif re.search(r'(?:翻?译[成为]|英译)[中汉][文语]?', q_text):
                target_lang = 'zh'
            elif re.search(r'translat|翻译', combined_dir, re.I):
                target_lang = 'zh' if not CJK_CHAR_PATTERN.search(q_text) else 'generic'

        multi_item = multi_text or len(q.inputs) > 1
        if partial_translation_blanks(q_text) or (
                PARTIAL_TRANSLATION_DIRECTION_PATTERN.search(combined_dir)
                and PARTIAL_TRANSLATION_BLANK_PATTERN.search(q_text)):
            suffix = "按题号分别编号输出" if multi_item else "不要带题号"
            lines.append("   （补全句子翻译题：横线处填括号里中文对应的英文。"
                         "只输出横线处要填的英文，不要重复题干里已给出的英文，不要输出整句，也不要带中文或括号；"
                         f"要与横线前后的英文语法衔接，横线在句首时首字母大写，末尾不加句号，{suffix}）")
        elif target_lang == 'en':
            suffix = "请按题号分别编号输出" if multi_item else "不要保留中文原文或题号"
            lines.append(f"   （翻译题：把原文完整翻译成英文，只输出英文译文，{suffix}）")
        elif target_lang == 'zh':
            suffix = "请按题号分别编号输出" if multi_item else "不要保留英文原文或题号"
            lines.append(f"   （翻译题：把原文完整翻译成中文，只输出中文译文，{suffix}）")
        elif target_lang == 'generic':
            suffix = "请按题号分别编号输出" if multi_item else "不要保留原文或题号"
            lines.append(f"   （翻译题：请按题目指示完成翻译，只输出译文，{suffix}）")
        else:
            requirement = question_writing_requirement(q, directions)
            if requirement is not None:
                lines[0] = f"{q.number}. 【写作题】{q.text}"
                lines.extend(self._writing_instructions(requirement))
            else:
                lines.append("   （请提供简洁准确的回答，如果不是翻译题，那么只用英文回答）")
        lines.append("")
        return lines

    _WRITING_GENRE_HINTS = {
        "practical": (
            "文体与结构：按英文应用文规范分段（必要时带明确主题行或称呼、开篇点明目的、"
            "中间 2 段篇幅均衡地展开关键信息、背景原因与后续安排、结尾用 1-2 句礼貌致谢或确认配合并落款），"
            "语气专业礼貌、条理清晰，段间善用自然衔接表达（如 Furthermore、In addition、Prior to、Consequently 等），"
            "不写空泛抒情或重复客套话"
        ),
        "essay": (
            "文体与结构：分 3 个篇幅均衡的自然段（开篇切题亮明观点、主体段用具体理由与事例充分展开、结尾自然收束），"
            "每段围绕清晰主题句推进，段间善用自然逻辑衔接，不堆砌空洞口号"
        ),
        "narrative": (
            "文体与结构：分 2-3 个篇幅均衡的自然段按时间或体验顺序展开具体细节，语气自然真实，段间过渡流畅，避免生硬公文腔"
        ),
        "general": (
            "文体与结构：按题目情境分 2-3 个自然段展开，各段篇幅均衡，开篇切题、主体有具体细节支撑、结尾自然收束"
        ),
    }

    @classmethod
    def _writing_instructions(cls, requirement: WritingRequirement) -> List[str]:
        source = "题目要求" if requirement.explicit else "题目没写明字数，按常规写作题"
        genre_hint = cls._WRITING_GENRE_HINTS.get(requirement.genre, cls._WRITING_GENRE_HINTS["general"])
        return [
            f"   （写作题：{source}，正文不少于 {requirement.min_words} 个英文单词，"
            f"目标 {requirement.min_words}-{requirement.max_words} 词，宁多勿少；字数不足会被扣分）",
            "   （内容充实：逐条覆盖材料里的全部信息要点，并结合情境充分展开背景原因、具体影响、细节安排与预期效果；"
            "实质内容应占正文 80% 以上，结尾客套与联系提示点到为止，绝不把同一意思换句话连写两遍凑字数）",
            f"   （{genre_hint}）",
            "   （语言地道通顺与句式多样：优先保证每句话语法准确、主谓一致、时态统一、冠词和介词搭配地道；"
            "避免全篇平铺直叙的简单句，自然交替使用定语/状语从句、非谓语短语、介词前置或正式条件倒装（如 Should you require...）等多样句式，"
            "同时避免中式直译、逗号拼接句、过长绕口的从句套娃以及语域错位搭配（如普通商务会谈不用外交辞令 bilateral，"
            "同一句不混用纸质信件 enclose 与邮件 attach）；写完先通读改顺后再输出）",
            "   （去模板化与用词：主动选用大学英语六级（CET-6）及以上水平的准确进阶词汇与专业商务/学术搭配，"
            "避免全篇停留在初高中基础高频词；同一实词不要反复重复，结合语境自然同义替换（如 meeting 可交替用 discussion/session/appointment）；"
            "同时避开机械套话，如 In today's fast-paced world、plays a vital role、delve into、It is undeniable that、"
            "Firstly/Secondly/In conclusion 的生硬套用，也不要为了炫技硬塞不合语境的生僻词）",
            "   （规范与拼写零容错：直接输出可提交的正文纯文本，不要用 Markdown（不要 **、#、列表符号），不要写字数统计或解释；"
            "严禁编造材料里没有给出的人名、公司名、邮箱、网址或电话号码（自造拼合域名如 sales@xxx.com 极易被评分系统误判为拼写错误），"
            "署名仅用材料里的身份或职务；输出前逐词核对拼写、大小写、标点及日期格式，全篇统一美式或英式拼写）",
        ]

    def _build_my_voice_text(self, q: Question) -> List[str]:
        lines = [
            f"{q.number}. 【My voice文字作答】{q.text}",
            "   要求：只输出一段可直接填写到输入框的英文介绍。",
            "   限制：500字符以内，不要说明自己无法录音或上传。",
            "",
        ]
        return lines

    def build_speaking_script(self, q: Question, directions: str = "",
                              target_seconds: float = 90.0) -> str:
        target_seconds = float(target_seconds or 90.0)
        words_low = max(60, int(target_seconds * 2.1))
        words_high = max(words_low + 20, int(target_seconds * 2.6))

        lines = [
            "【口语录音题】页面上只有一个计时录音按钮，没有参考答案，需要你自己说一段英文。",
            f"【题目要求】{(q.text or '').strip()[:900]}",
        ]
        if directions and directions.strip() and directions.strip() not in (q.text or ''):
            lines.append(f"【题目指示】{directions.strip()[:400]}")
        if self.vocab_store and len(self.vocab_store):
            lines.append("【本单元 Vocabulary（尽量自然地用上这些表达，不要硬塞）】")
            lines.extend(self.vocab_store.prompt_lines(24))
        lines.extend([
            "【输出要求】",
            "1. 只输出可以直接朗读的英文正文；不要标题、不要 markdown、不要括号说明、不要中文。",
            f"2. 长度约 {words_low}-{words_high} 词，句子短、口语化，适合朗读。",
            "3. 紧扣题目要求组织内容，并结合相关材料给出具体回答。",
        ])
        return "\n".join(lines)

    def _build_unknown(self, q: Question) -> List[str]:
        lines = [f"{q.number}. 【题】{q.text}"]
        for opt in q.options:
            lines.append(f"   {opt.letter}. {opt.text}")
        lines.append("")
        return lines

    def _format_instructions(self, type_counts: Dict[QuestionType, int], *,
                             writing_count: int = 0) -> List[str]:
        lines = ["-" * 50, "请按以下格式回答："]

        has_single = (
                QuestionType.SINGLE_CHOICE in type_counts or
                QuestionType.VOCABULARY_TEST in type_counts or
                QuestionType.LISTENING_CHOICE in type_counts or
                QuestionType.VIDEO_CHOICE in type_counts
        )
        has_multiple = QuestionType.MULTIPLE_CHOICE in type_counts

        if has_single and not has_multiple:
            lines.append("单选题: 直接返回选项字母，如：A 或 1.A")
            lines.append("注意：每道题只选一个答案！")

        elif has_multiple and not has_single:
            lines.append("多选题: 返回多个字母，如：AB 或 1.AB")
            lines.append("注意：每道题可能有一个或多个正确答案！")

        elif has_single and has_multiple:
            lines.append("混合题型：")
            lines.append("- 单选题: 返回单个字母，如：A")
            lines.append("- 多选题: 返回多个字母，如：AB")
            lines.append("请仔细判断每道题是单选还是多选！")
            lines.append("判断依据：题目明确标注'多选'或有多个正确选项时选多个，否则单选")

        if QuestionType.BANKED_CLOZE in type_counts or QuestionType.DROPDOWN_SELECT in type_counts:
            lines.append("选词/选择填空: 1.答案1 2.答案2 ...（答案可以是多词短语）")

        if QuestionType.FILL_IN in type_counts:
            lines.append("填空题: 每空一行，按空号编号：\n1. 答案1\n2. 答案2 ...（可多词，保留小数）")

        if QuestionType.LISTENING_FILL_IN in type_counts:
            lines.append("听力/视频填空题: 每空一行，按空号编号：\n1. 答案1\n2. 答案2 ...（照抄转写原文，保留小数）")

        if QuestionType.TRUE_FALSE in type_counts:
            lines.append("判断题: 每题回答 T 或 F，如：1.T 2.F")

        if writing_count:
            lines.append("写作题: 1.完整正文（达到上面的字数要求，纯文本）")
        if type_counts.get(QuestionType.TEXT, 0) > writing_count:
            lines.append("简答题: 1.答案内容...")

        if QuestionType.MY_VOICE_TEXT in type_counts:
            lines.append("My voice文字作答: 1.英文介绍内容（500字符以内）")

        if QuestionType.SORTING in type_counts:
            lines.append("排序题: 按题号返回排序后的字母，如：1.B E A D C F")

        if QuestionType.MATCHING in type_counts:
            lines.append("匹配题: 每空一个字母，格式：1.B 2.A 3.F（不要写单词）")

        if QuestionType.PARAGRAPH_MATCH in type_counts:
            lines.append("段落信息匹配: 1.H 2.N ...（只填段落字母，同一段可重复）")

        if QuestionType.LINK_MATCH in type_counts:
            lines.append("连线匹配: 提示序号配选项字母，格式：1.D 2.C 3.A 4.B（不要写选项原文）")

        lines.append("-" * 50)
        return lines

    def _build_dropdown_select(self, q: Question) -> List[str]:
        if not q.banked_blanks:
            lines = [f"{q.number}. 【选择填空】{q.text}"]
            total = (q.answer_count
                     or len(re.findall(r'\(\d+\)|\b\d{1,2}\)', q.text))
                     or 1)
            lines.append(f"   （共 {total} 个空，按空号 1..{total} 顺序作答）")
            if q.banked_options:
                lines.append(f"   可选选项: {', '.join(q.banked_options)}")
                lines.append("   （只能从选项中选择；必要时按语法改变词形，句首记得大写）")
            lines.append("   要求：按顺序给出答案，格式：1.答案1 2.答案2 ...")
            lines.append("")
            return lines

        lines = [
            f"{q.number}. 【选择填空】请从选项中选择合适的词填入空白处：",
            f"   可选选项: {', '.join(q.banked_options)}",
            ""
        ]
        for line in (q.text or "").splitlines():
            if line.startswith("【全文】"):
                lines.append(f"   全文: {line[len('【全文】'):].strip()[:6000]}")
                break
        lines.append("")

        for i, blank in enumerate(q.banked_blanks, 1):
            context = blank['context'][:400] + "..." if len(blank['context']) > 400 else blank['context']
            context = re.sub(r'<[^>]+>', '', context)
            lines.append(f"   空{i}: {context}")

        lines.append("")
        lines.append("要求：按顺序给出答案，格式：1.do 2.make ...")
        lines.append("")
        return lines
