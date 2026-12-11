"""文本转语音（Windows SAPI / 其他后端）。

拆分第 2 步从 UnipusAI_Helper.py 原样搬入。
"""
import hashlib
import os
import re
import shutil
import random
import subprocess
import tempfile
import time
from typing import Any, Dict, Tuple

from unipus_helper.app_runtime import logger


class TTSEngine:

    EDGE_VOICE = "en-US-AriaNeural"
    EDGE_FAILURE_LIMIT = 2
    CACHE_LIMIT = 16
    WORDS_PER_SECOND = 2.4
    SAPI_RATE = 0

    def __init__(self, engine: str = "auto", voice: str = "", proxy: str = "", rate: str = "+0%"):
        self.engine = (engine or "auto").strip().lower()
        self.voice = (voice or "").strip()
        self.proxy = (proxy or os.environ.get("UNIPUS_TTS_PROXY", "") or "").strip()
        self.rate = rate or "+0%"
        self.last_error = ""
        self._edge_failures = 0
        self._cache: Dict[str, Tuple[str, bytes]] = {}

    def apply_config(self, engine: str = "auto", voice: str = "", proxy: str = "") -> bool:
        """保存配置后原地热更新引擎、音色与代理；有变化时清空音频缓存和 Edge 失败计数。

        返回是否发生了变化。执行器（AnswerExecutor / PublishAnswerExecutor）共享同一实例，一处更新三处生效。"""
        new_engine = (engine or "auto").strip().lower()
        new_voice = (voice or "").strip()
        new_proxy = (proxy or os.environ.get("UNIPUS_TTS_PROXY", "") or "").strip()
        if (new_engine, new_voice, new_proxy) == (self.engine, self.voice, self.proxy):
            return False
        self.engine, self.voice, self.proxy = new_engine, new_voice, new_proxy
        self._cache.clear()
        self._edge_failures = 0
        self.last_error = ""
        return True

    @property
    def enabled(self) -> bool:
        return self.engine not in ("off", "none", "disable", "disabled")

    def synthesize(self, text: str, max_seconds: float = 110.0) -> Tuple[str, bytes]:
        if not self.enabled:
            self.last_error = "TTS 已在配置里关闭"
            return "", b""

        spoken = self.prepare_text(text, max_seconds)
        if not spoken:
            self.last_error = "没有可朗读的英文文本"
            return "", b""

        key = hashlib.md5(f"{spoken}|{self.voice}|{self.rate}".encode()).hexdigest()
        cached = self._cache.get(key)
        if cached:
            print(f"    TTS 复用缓存（{len(spoken.split())} 词）")
            return cached

        errors = []
        for name in self._engine_order():
            fmt, data = self._run_engine(name, spoken)
            if data:
                if len(self._cache) >= self.CACHE_LIMIT:
                    self._cache.clear()
                self._cache[key] = (fmt, data)
                print(f"    TTS({name}) 合成 {len(spoken.split())} 词 / {len(data)} 字节")
                return fmt, data
            errors.append(f"{name}: {self.last_error}")
        self.last_error = "; ".join(e for e in errors if e)
        return "", b""

    def _engine_order(self) -> Tuple[str, ...]:
        if self.engine in ("sapi", "system", "windows"):
            return ("sapi",)
        if self.engine == "edge":
            return ("edge",)
        return ("edge", "sapi")

    def _run_engine(self, name: str, text: str) -> Tuple[str, bytes]:
        try:
            if name == "edge":
                return self._synth_edge(text)
            return self._synth_sapi(text)
        except Exception as exc:
            self.last_error = f"{name} 合成异常: {str(exc)[:120]}"
            logger.error("TTS 合成失败", exc_info=True)
            return "", b""

    def prepare_text(self, text: str, max_seconds: float = 110.0) -> str:
        raw = (text or '').replace('\r', '\n')
        raw = re.sub(r'^[ \t]*```[a-zA-Z]*[ \t]*$', '', raw, flags=re.M)
        raw = re.sub(r'```', ' ', raw)
        raw = re.sub(r'[*_`#>]+', ' ', raw)

        kept = []
        for line in raw.split('\n'):
            line = line.strip()
            if not line:
                continue
            if not re.search(r'[A-Za-z]{2}', line):
                continue
            line = re.sub(r'^[\s\-–—•\d]+[.、)）:：]\s*', '', line)
            kept.append(line)
        spoken = ' '.join(kept)
        spoken = re.sub(r'[（(][^）)]*[\u4e00-\u9fa5][^）)]*[）)]', ' ', spoken)
        spoken = re.sub(r'\s+', ' ', spoken).strip()
        if not spoken:
            return ""
        return self._trim_to_seconds(spoken, max_seconds)

    def _trim_to_seconds(self, text: str, max_seconds: float) -> str:
        budget = int(max(15.0, float(max_seconds or 0)) * self.WORDS_PER_SECOND)
        words = text.split()
        if len(words) <= budget:
            return text

        clipped = ' '.join(words[:budget])
        end = max(clipped.rfind('. '), clipped.rfind('! '), clipped.rfind('? '))
        if end >= len(clipped) * 0.6:
            clipped = clipped[:end + 1]
        return clipped.strip()

    def _synth_edge(self, text: str) -> Tuple[str, bytes]:
        if self._edge_failures >= self.EDGE_FAILURE_LIMIT:
            self.last_error = "edge-tts 连续失败，本轮改用离线引擎"
            return "", b""
        try:
            import edge_tts
        except Exception:
            self._edge_failures = self.EDGE_FAILURE_LIMIT
            self.last_error = "未安装 edge-tts（pip install edge-tts 后自动启用）"
            return "", b""

        voice = self.voice or self.EDGE_VOICE
        path = os.path.join(tempfile.gettempdir(),
                            f"unipus_tts_{int(time.time() * 1000)}_{random.randint(100, 999)}.mp3")
        kwargs = {"rate": self.rate}
        if self.proxy:
            kwargs["proxy"] = self.proxy
        try:
            try:
                self._edge_save(edge_tts, text, voice, path, kwargs)
            except TypeError:
                self._edge_save(edge_tts, text, voice, path, {})
            with open(path, 'rb') as handle:
                data = handle.read()
            if not data:
                raise RuntimeError("edge-tts 返回空音频")
            self._edge_failures = 0
            return "mp3", data
        except Exception as exc:
            self._edge_failures += 1
            self.last_error = f"edge-tts 合成失败: {str(exc)[:120]}"
            return "", b""
        finally:
            try:
                if os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass

    @staticmethod
    def _edge_save(edge_tts, text: str, voice: str, path: str, kwargs: Dict[str, Any]):
        import asyncio

        async def run():
            communicate = edge_tts.Communicate(text, voice, **kwargs)
            await communicate.save(path)

        asyncio.run(run())

    @staticmethod
    def _decode_console(raw: bytes) -> str:
        for encoding in ('utf-8', 'mbcs', 'gbk'):
            try:
                return raw.decode(encoding)
            except Exception:
                continue
        return raw.decode('utf-8', 'ignore')

    def _synth_sapi(self, text: str) -> Tuple[str, bytes]:
        powershell = shutil.which("powershell") or shutil.which("pwsh")
        if not powershell:
            self.last_error = "未找到 powershell，无法使用 Windows 语音合成"
            return "", b""

        stamp = f"{int(time.time() * 1000)}_{random.randint(100, 999)}"
        txt_path = os.path.join(tempfile.gettempdir(), f"unipus_tts_{stamp}.txt")
        wav_path = os.path.join(tempfile.gettempdir(), f"unipus_tts_{stamp}.wav")
        with open(txt_path, 'w', encoding='utf-8') as handle:
            handle.write(text)

        script = SAPI_TTS_SCRIPT.replace('__RATE__', str(int(self.SAPI_RATE)))
        env = dict(os.environ)
        env['UNIPUS_TTS_TEXT'] = txt_path
        env['UNIPUS_TTS_OUT'] = wav_path
        env['UNIPUS_TTS_VOICE'] = self.voice

        creation_flags = 0x08000000 if os.name == 'nt' else 0
        try:
            completed = subprocess.run(
                [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-Command", script],
                capture_output=True, timeout=180, env=env,
                creationflags=creation_flags,
            )
            if completed.returncode != 0:
                detail = self._decode_console(completed.stderr or completed.stdout or b'')
                self.last_error = f"SAPI 失败: {detail.strip()[:160]}"
                return "", b""
            with open(wav_path, 'rb') as handle:
                data = handle.read()
            if not data:
                self.last_error = "SAPI 返回空音频"
                return "", b""
            return "wav", data
        except Exception as exc:
            self.last_error = f"SAPI 异常: {str(exc)[:120]}"
            return "", b""
        finally:
            for path in (txt_path, wav_path):
                try:
                    if os.path.exists(path):
                        os.remove(path)
                except OSError:
                    pass


SAPI_TTS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
try { $synth.Rate = __RATE__ } catch { }
$installed = @($synth.GetInstalledVoices())

$candidates = New-Object System.Collections.ArrayList
if ($env:UNIPUS_TTS_VOICE) { [void]$candidates.Add($env:UNIPUS_TTS_VOICE) }
foreach ($item in $installed) {
  if ($item.Enabled -and $item.VoiceInfo.Culture.Name -like 'en*') {
    [void]$candidates.Add($item.VoiceInfo.Name)
  }
}
foreach ($item in $installed) {
  if ($item.Enabled) { [void]$candidates.Add($item.VoiceInfo.Name) }
}

foreach ($name in $candidates) {
  if (-not $name) { continue }
  try { $synth.SelectVoice($name); break } catch { }
}

$text = [System.IO.File]::ReadAllText($env:UNIPUS_TTS_TEXT, [System.Text.Encoding]::UTF8)
$synth.SetOutputToWaveFile($env:UNIPUS_TTS_OUT)
$synth.Speak($text)
$synth.Dispose()
"""
