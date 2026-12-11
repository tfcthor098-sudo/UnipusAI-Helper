"""OpenAI 兼容接口客户端。

拆分第 2 步从 UnipusAI_Helper.py 原样搬入。调试开关一律读 app_runtime.DEBUG_MODE。
"""
import base64
import hashlib
import random
import threading
import time
from typing import Any, Dict, List, Optional

from openai import OpenAI

from unipus_helper import app_runtime
from unipus_helper.app_runtime import Config, logger


class OpenAICompatibleClient:

    SYSTEM_PROMPT = """你是一个专业的英语教学助手，擅长分析英语题目。
请根据题目要求给出准确答案，注意区分不同题型：
- 词汇匹配题：根据英文选中文，或根据中文选英文
- 选词填空：选择最合适的单词填入
- 阅读理解：基于文章内容作答
- 听力选择题：基于音频转写内容作答
- 视频选择题：基于视频转写内容作答
- 排序题：根据材料出现顺序返回选项字母序列"""

    def __init__(self, config: Config):
        self.config = config
        self.enabled = bool(
            (getattr(config, 'api_key', '') or '').strip()
            and (getattr(config, 'base_url', '') or '').strip()
            and (getattr(config, 'model', '') or '').strip()
        )
        self.client = OpenAI(api_key=config.api_key, base_url=config.base_url) if self.enabled else None
        self.conversation_history: List[Dict] = []
        self.material_messages: List[Dict] = []
        self.current_chapter_id: Optional[str] = None
        self.accumulated_passages: set = set()

    def apply_config(self, config: Config) -> None:
        """保存配置后原地热更新：只换接口与生成参数，已积累的对话、材料和阅读节奏钩子保持不动。"""
        old = getattr(self, 'config', None)
        old_endpoint = (getattr(old, 'api_key', None), getattr(old, 'base_url', None))
        self.config = config
        self.enabled = bool(
            (getattr(config, 'api_key', '') or '').strip()
            and (getattr(config, 'base_url', '') or '').strip()
            and (getattr(config, 'model', '') or '').strip()
        )
        if not self.enabled:
            self.client = None
        elif getattr(self, 'client', None) is None or old_endpoint != (config.api_key, config.base_url):
            self.client = OpenAI(api_key=config.api_key, base_url=config.base_url)

    def start_new_chapter(self, chapter_id: str):
        self.current_chapter_id = chapter_id
        print(f" 记录章节: {chapter_id[:50]}")

    def force_reset(self, chapter_id: str):
        self.conversation_history = []
        self.material_messages = []
        self.current_chapter_id = chapter_id
        self.accumulated_passages = set()
        print(f" 强制重置章节: {chapter_id[:50]}")

    def add_passage_if_new(self, passage: str) -> bool:
        return self._add_context_if_new(passage, "阅读材料", "材料")

    def add_audio_transcript_if_new(self, transcript: str) -> bool:
        return self._add_context_if_new(transcript, "听力音频转写", "音频转写")

    def add_video_transcript_if_new(self, transcript: str) -> bool:
        return self._add_context_if_new(transcript, "视频转写", "视频转写")

    def _add_context_if_new(self, content: str, label: str, ack_label: str) -> bool:
        if not content or not content.strip() or (label == '阅读材料' and len(content) < 50):
            return False

        passage_hash = hashlib.md5(content.encode()).hexdigest()[:16]

        if passage_hash in self.accumulated_passages:
            print(f"    {ack_label}已存在，跳过")
            return False

        if label == '阅读材料':
            pause = getattr(self, 'reading_pause', None)
            if pause is not None and not pause(content):
                return False

        self.accumulated_passages.add(passage_hash)
        material_index = len(self.accumulated_passages)

        passage_msg = {
            "role": "user",
            "content": f"【{label} {material_index}】\n\n{content}\n\n请理解以上内容，等待后续问题。"
        }
        self.material_messages.append(passage_msg)
        self.material_messages.append({
            "role": "assistant",
            "content": f"我已理解{ack_label} {material_index}。请提出问题。"
        })

        print(f"    新增{ack_label}（{len(content)}字符），当前共{len(self.accumulated_passages)}份上下文")
        return True

    @staticmethod
    def _is_image_unsupported_error(exc: Exception) -> bool:
        text = str(exc).lower()
        if not any(word in text for word in
                   ('image', 'vision', 'multimodal', 'image_url', 'unsupported content')):
            return False
        status = getattr(exc, 'status_code', None)
        if status is None:
            status = getattr(getattr(exc, 'response', None), 'status_code', None)
        return status is None or status in (400, 404, 413, 415, 422)

    def ask(self, prompt: str, retry_count: int = 3, stop_requested: Optional[threading.Event] = None,
            screenshot: Optional[bytes] = None, remember: bool = True,
            require_image: bool = False) -> Optional[str]:
        # 先取局部引用：保存配置时可能热更新 self.client / self.config，进行中的这次请求保持用旧对象。
        client = self.client
        config = getattr(self, 'config', None)
        if not getattr(self, 'enabled', True) or client is None:
            print("    未配置 AI 接口，无法调用大模型作答")
            return None
        if require_image and not screenshot:
            print("   需要题目图片上下文但截图不可用，停止作答")
            return None
        print(f"当前ai对话历史共{len(self.conversation_history)}条")
        max_tokens = max(config.max_tokens, 32768)
        for attempt in range(retry_count):
            if stop_requested is not None and stop_requested.is_set():
                return None
            try:
                ask_prompt = prompt
                if attempt > 0:
                    ask_prompt = prompt + "\n\n【重要】请直接给出最终答案，不要输出推理过程，不要解释。"
                user_message: Dict[str, Any] = {"role": "user", "content": ask_prompt}
                if screenshot:
                    user_message = {"role": "user", "content": [
                        {"type": "text", "text": ask_prompt},
                        {"type": "image_url", "image_url": {
                            "url": "data:image/png;base64," +
                                   base64.b64encode(screenshot).decode('ascii')}},
                    ]}
                messages = [
                    {"role": "system", "content": self.SYSTEM_PROMPT},
                    *getattr(self, 'material_messages', []),
                    *self.conversation_history,
                    user_message,
                ]

                if app_runtime.DEBUG_MODE:
                    print("\n" + "=" * 60)
                    print(" [DEBUG] API 请求详情")
                    print(f"   base_url: {config.base_url}")
                    print(f"   model:    {config.model}")
                    print(f"   temperature: {config.temperature}")
                    print(f"   max_tokens:  {max_tokens}")
                    print(f"   消息条数: {len(messages)}")
                    for i, msg in enumerate(messages):
                        role = msg["role"]
                        content = msg["content"]
                        preview = content[:300] + "..." if len(content) > 300 else content
                        print(f"   [{i}] {role}: {preview}")
                    print("=" * 60 + "\n")

                shot = f"，附截图 {len(screenshot) // 1024} KB" if screenshot else ""
                material_characters = sum(
                    len(msg.get('content', '')) for msg in getattr(self, 'material_messages', [])
                    if isinstance(msg.get('content'), str)
                )
                print(f"【请求】已向 AI 发送请求（题目提示 {len(ask_prompt)} 字，"
                      f"阅读/音视频材料 {material_characters} 字，消息 {len(messages)} 条{shot}，"
                      f"max_tokens={max_tokens}，"
                      f"第 {attempt + 1}/{retry_count} 次），等待 {config.model} 返回...")
                request_started = time.time()

                request_tokens = max_tokens
                while True:
                    try:
                        response = client.chat.completions.create(
                            model=config.model,
                            messages=messages,
                            temperature=config.temperature,
                            max_tokens=request_tokens
                        )
                        break
                    except Exception as exc:
                        message = str(exc).lower()
                        rejects_budget = ('max_tokens' in message or 'max output' in message
                                          or 'too large' in message or 'maximum context' in message)
                        if rejects_budget and request_tokens > 4096:
                            print(f"    模型不接受 max_tokens={request_tokens}，减半到 {request_tokens // 2} 重试")
                            request_tokens //= 2
                            continue
                        raise
                max_tokens = request_tokens

                elapsed = time.time() - request_started
                finish_reason = response.choices[0].finish_reason
                answer = (response.choices[0].message.content or "").strip()
                print(f"【返回】AI 已返回（耗时 {elapsed:.1f}s，finish_reason={finish_reason}，"
                      f"{len(answer)} 字）")

                if app_runtime.DEBUG_MODE:
                    print("\n" + "=" * 60)
                    print(" [DEBUG] API 响应详情")
                    print(f"   model:        {response.model}")
                    print(f"   finish_reason:{finish_reason}")
                    print(f"   usage:        {response.usage}")
                    print(f"   answer:       {answer[:500]}{'...' if len(answer) > 500 else ''}")
                    print("=" * 60 + "\n")

                if not answer:
                    if finish_reason == 'length':
                        if attempt == retry_count - 1:
                            print("推理耗尽 token，已达到最大重试次数")
                            return None
                        if max_tokens < 32768:
                            max_tokens = min(max_tokens * 2, 32768)
                        print(f"推理耗尽 token（finish_reason=length），使用 max_tokens="
                              f"{max_tokens} 和简化问法重试")
                        continue
                    print(f"模型返回空内容（finish_reason={finish_reason}）")
                    return None

                if remember:
                    self.conversation_history.append({"role": "user", "content": prompt})
                    self.conversation_history.append({"role": "assistant", "content": answer})

                    self.conversation_history = self.conversation_history[-20:]

                print(f"AI回答: {answer}")
                return answer

            except Exception as e:
                if screenshot is not None and self._is_image_unsupported_error(e):
                    if require_image:
                        print("   接口无法识别题目图片，停止作答")
                        return None
                    screenshot = None
                    print("   接口拒绝图片，改用纯文本重试")
                if app_runtime.DEBUG_MODE:
                    import traceback
                    print("\n" + "=" * 60)
                    print(" [DEBUG] API 调用异常详情")
                    print(f"   异常类型: {type(e).__name__}")
                    print(f"   异常信息: {e}")
                    if hasattr(e, 'response'):
                        try:
                            print(f"   HTTP 状态码: {e.response.status_code}")
                            print(f"   响应头: {dict(e.response.headers)}")
                            print(f"   响应体: {e.response.text[:1000]}")
                        except:
                            pass
                    if hasattr(e, 'body'):
                        try:
                            print(f"   错误body: {e.body}")
                        except:
                            pass
                    if hasattr(e, 'status_code'):
                        print(f"   status_code: {e.status_code}")
                    print(f"   完整堆栈:")
                    traceback.print_exc()
                    print("=" * 60 + "\n")

                if attempt < retry_count - 1:
                    delay = (2 ** attempt) + random.random()
                    if stop_requested is not None:
                        if stop_requested.wait(delay):
                            return None
                    else:
                        time.sleep(delay)
                error_msg = str(e)
                print(f"AI调用失败: {error_msg[:50]}")
                logger.error(f"详细错误: {error_msg}", exc_info=True)

        return None
