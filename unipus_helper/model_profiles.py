"""多模型方案：config.json 里的 ``model_profiles`` / ``active_model_id`` 归一化、校验与切换。

顶层 ``api_key`` / ``base_url`` / ``model`` / ``max_tokens`` / ``temperature`` 始终与当前启用的方案同步，
``Config.from_dict`` 和旧版本程序只读顶层字段，所以多方案对它们完全透明。纯函数，不依赖 Qt / Selenium。
"""
from __future__ import annotations

import copy
from urllib.parse import urlparse

PROFILE_FIELDS = ("api_key", "base_url", "model", "max_tokens", "temperature")
AI_FIELDS = (("api_key", "API Key"), ("base_url", "API 地址"), ("model", "模型名称"))
DEFAULT_MAX_TOKENS = 32768
DEFAULT_TEMPERATURE = 0.3
NAME_LIMIT = 40


def _text(value):
    return "" if value is None else str(value).strip()


def _int_or(value, default):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _float_or(value, default):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def _profile_from_top(cfg, profile_id="default"):
    model = _text(cfg.get("model"))
    return {"id": profile_id, "name": (model or "默认模型")[:NAME_LIMIT],
            "api_key": _text(cfg.get("api_key")), "base_url": _text(cfg.get("base_url")), "model": model,
            "max_tokens": _int_or(cfg.get("max_tokens"), DEFAULT_MAX_TOKENS),
            "temperature": _float_or(cfg.get("temperature"), DEFAULT_TEMPERATURE)}


def clean_profiles(profiles):
    """清洗方案列表：补全唯一 id、截断名称、去首尾空白、数值字段给默认值。丢弃非字典项。"""
    cleaned, used = [], set()
    for index, raw in enumerate(item for item in (profiles or []) if isinstance(item, dict)):
        pid = _text(raw.get("id"))
        if not pid or pid in used:
            number = index + 1
            while f"profile-{number}" in used:
                number += 1
            pid = f"profile-{number}"
        used.add(pid)
        model = _text(raw.get("model"))
        name = _text(raw.get("name")) or model or f"模型方案 {index + 1}"
        cleaned.append({"id": pid, "name": name[:NAME_LIMIT],
                        "api_key": _text(raw.get("api_key")), "base_url": _text(raw.get("base_url")),
                        "model": model,
                        "max_tokens": _int_or(raw.get("max_tokens"), DEFAULT_MAX_TOKENS),
                        "temperature": _float_or(raw.get("temperature"), DEFAULT_TEMPERATURE)})
    return cleaned


def active_profile(cfg):
    active_id = _text(cfg.get("active_model_id"))
    return next((p for p in cfg.get("model_profiles") or () if isinstance(p, dict) and p.get("id") == active_id), None)


def sync_active_profile_to_top(cfg):
    """把启用方案的 5 个字段写回顶层；没有启用方案时保留顶层（允许清空 AI 只用官方答案接口）。"""
    out = dict(cfg)
    profile = active_profile(out)
    if profile is not None:
        for key in PROFILE_FIELDS:
            out[key] = profile.get(key)
    return out


def normalize_model_profiles(cfg):
    """返回归一化副本：旧配置自动迁移为默认方案，启用方案缺失时取第一条，并同步顶层字段。"""
    out = copy.deepcopy(dict(cfg or {}))
    profiles = out.get("model_profiles")
    has_ai = any(_text(out.get(key)) for key, _ in AI_FIELDS)
    # 没有方案列表（旧配置），或列表为空但顶层手填了 AI 字段：都按旧配置迁移成默认方案。
    # 在配置窗口里删光方案时保存会同时清空顶层，不会被这里“复活”。
    if not isinstance(profiles, list) or (not profiles and has_ai):
        out["model_profiles"] = [_profile_from_top(out)] if has_ai else []
        out["active_model_id"] = "default" if has_ai else ""
        return out
    out["model_profiles"] = clean_profiles(profiles)
    if active_profile(out) is None:
        out["active_model_id"] = out["model_profiles"][0]["id"] if out["model_profiles"] else ""
    return sync_active_profile_to_top(out)


def validate_model_profiles(profiles, active_id=""):
    """校验每条方案：AI 三项要么都空要么填全，温度 0–2，最大 Token 为正整数。返回 (ok, 中文提示)。"""
    for index, profile in enumerate(profiles or []):
        if not isinstance(profile, dict):
            return False, f"第 {index + 1} 个模型方案格式无效"
        name = _text(profile.get("name")) or _text(profile.get("model")) or f"第 {index + 1} 个方案"
        filled = [key for key, _ in AI_FIELDS if _text(profile.get(key))]
        if 0 < len(filled) < len(AI_FIELDS):
            missing = [label for key, label in AI_FIELDS if not _text(profile.get(key))]
            return False, f"模型方案「{name}」请补全：" + "、".join(missing)
        try:
            tokens = int(str(profile.get("max_tokens", DEFAULT_MAX_TOKENS)).strip())
        except (TypeError, ValueError):
            return False, f"模型方案「{name}」的最大 Token 数必须是正整数"
        if tokens <= 0:
            return False, f"模型方案「{name}」的最大 Token 数必须是正整数"
        try:
            temperature = float(str(profile.get("temperature", DEFAULT_TEMPERATURE)).strip())
        except (TypeError, ValueError):
            return False, f"模型方案「{name}」的温度必须是 0–2 之间的数字"
        if not 0 <= temperature <= 2:
            return False, f"模型方案「{name}」的温度必须是 0–2 之间的数字"
    ids = [_text(p.get("id")) for p in profiles or [] if isinstance(p, dict)]
    if active_id and ids and active_id not in ids:
        return False, "当前使用的模型方案不存在，请重新选择"
    return True, ""


def merge_top_into_active(cfg, values):
    """旧式保存（只传顶层 AI 字段、不带 model_profiles）：把顶层改动写进启用方案，列表为空且填了 AI 时新建默认方案。"""
    out = dict(cfg)
    profiles = [dict(p) for p in out.get("model_profiles") or [] if isinstance(p, dict)]
    touched = {key: values[key] for key in PROFILE_FIELDS if key in values}
    if not touched:
        out["model_profiles"] = profiles
        return out
    active_id = _text(out.get("active_model_id"))
    target = next((p for p in profiles if p.get("id") == active_id), None)
    if target is None:
        if not any(_text(out.get(key)) for key, _ in AI_FIELDS):
            out["model_profiles"] = profiles
            return out
        target = _profile_from_top(out, "default" if all(p.get("id") != "default" for p in profiles)
                                   else f"profile-{len(profiles) + 1}")
        profiles.append(target)
        out["active_model_id"] = target["id"]
    for key in PROFILE_FIELDS:
        target[key] = out.get(key)
    if "model" in touched and _text(target.get("name")) in ("", "默认模型"):
        target["name"] = (_text(out.get("model")) or "默认模型")[:NAME_LIMIT]
    out["model_profiles"] = profiles
    return out


def activate_model_profile(cfg, profile_id):
    """切换启用方案并同步顶层字段，返回 (新配置, 启用的方案)；找不到时抛 ValueError。"""
    out = normalize_model_profiles(cfg)
    profile = next((p for p in out["model_profiles"] if p["id"] == profile_id), None)
    if profile is None:
        raise ValueError("所选模型方案不存在")
    out["active_model_id"] = profile_id
    return sync_active_profile_to_top(out), dict(profile)


def public_profile_summaries(cfg):
    """主界面下拉列表用的安全视图：绝不包含 api_key。"""
    active_id = _text((cfg or {}).get("active_model_id"))
    rows = []
    for profile in (cfg or {}).get("model_profiles") or ():
        if not isinstance(profile, dict):
            continue
        base_url = _text(profile.get("base_url"))
        try:
            host = urlparse(base_url).netloc or base_url
        except ValueError:
            host = base_url
        rows.append({"id": _text(profile.get("id")), "name": _text(profile.get("name")) or _text(profile.get("model")),
                     "model": _text(profile.get("model")), "host": host,
                     "active": _text(profile.get("id")) == active_id,
                     "configured": all(_text(profile.get(key)) for key, _ in AI_FIELDS)})
    return rows


def active_model_name(cfg):
    profile = active_profile(cfg or {})
    if profile is not None:
        return _text(profile.get("name")) or _text(profile.get("model")) or "未配置"
    return _text((cfg or {}).get("model")) or "未配置"
