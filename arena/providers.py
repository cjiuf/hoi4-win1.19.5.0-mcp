# -*- coding: utf-8 -*-
"""L3 异构大模型战略大脑适配器（支持 OpenAI 兼容 / Anthropic Claude / Google Gemini / 离线启发式）。

特点：
  - 纯标准库 `urllib.request`，零第三方 SDK 依赖；
  - 绝不硬编码密钥，仅按 `ModelSpec.api_key_env` 在运行时从环境变量读取；
  - 支持注入 `http_post` 桩函数实现 100% 离线确定性单测。
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from arena.agent import BrainDecision, BrainFn
from autopilot.intent import COUNTRY_AI_INTENT_KINDS, StrategicIntent, make_intent

HttpPostFn = Callable[[str, Dict[str, str], Dict[str, Any], float], Dict[str, Any]]

_DEFAULT_URLS = {
    "openai_compat": "https://api.openai.com/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
}

_DEFAULT_ENV_KEYS = {
    "openai_compat": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
}


@dataclass(frozen=True)
class ModelSpec:
    """单国慢脑所绑定的模型与人设规格。"""

    provider: str = "heuristic"  # "openai_compat" | "anthropic" | "gemini" | "heuristic"
    model: str = "heuristic-v1"
    label: str = ""
    api_key_env: str = ""
    base_url: str = ""
    temperature: float = 0.35
    max_tokens: int = 2048
    timeout_s: float = 45.0
    persona: str = ""

    def display_label(self) -> str:
        return self.label or f"{self.provider}:{self.model}"

    def resolved_env_key(self) -> str:
        return self.api_key_env or _DEFAULT_ENV_KEYS.get(self.provider, "")


def _default_http_post(
    url: str, headers: Dict[str, str], body: Dict[str, Any], timeout_s: float
) -> Dict[str, Any]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=max(1.0, float(timeout_s))) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"LLM HTTP {exc.code}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"LLM 网络请求失败: {exc.reason}") from exc


def build_strategy_prompt(
    view: Dict[str, Any],
    *,
    persona: str = "",
    inbox_messages: Sequence[Dict[str, Any]] = (),
) -> Tuple[str, str]:
    """根据迷雾视角与收到的外交电报构造 (system_prompt, user_prompt)。"""
    obs = str(view.get("observer") or "UNK")
    allowed = ", ".join(sorted(COUNTRY_AI_INTENT_KINDS))
    sys_parts = [
        f"你是《钢铁雄心4》中 {obs} 的最高统帅部战略大脑。",
        "你只能依据给定迷雾情报做决策，严禁编造未提供的精确数值。",
        f"只输出严格紧凑的单行 JSON 对象，严禁输出 Markdown 以外的解释；允许的意图 kind 仅限: {allowed}（禁止控制游戏速度）。",
        "规则1: 自由外交密电只写进顶层 diplomatic_messages；仅当 self.incoming_diplomacy 非空且存在真实 handle 时才可使用 reply_diplomacy。",
        "规则2: 可下发 set_factory_policy 设定溢出军工/船坞权重（mil_weights/dock_weights），由快脑 0-Token 自动填满空闲工厂；可下发 set_research_policy 设定科研清单（queue）与路线（tracks），由快脑自动填满空科研槽。",
        'JSON 模板: {"thought_summary":"一句话简洁战略思考(<=80字)","intents":[{"kind":"queue_construction","params":{"building":"arms_factory","level":1},"ttl_days":30,"priority":60,"dedup_key":"build_1"},{"kind":"set_factory_policy","params":{"mil_weights":{"fighter":0.35,"medium_tank":0.25,"artillery":0.15,"infantry":0.15,"support":0.10},"max_per_line":50}},{"kind":"set_research_policy","params":{"tracks":["industry","electronics","air","armor"],"max_ahead_years":0.5}}],"diplomatic_messages":[{"to":"SOV","content":"简短电报(<=100字)"}]}',
    ]
    if persona:
        sys_parts.append(f"指挥风格与人设: {persona}")

    payload = {
        "date": view.get("date"),
        "date_raw": view.get("date_raw"),
        "fog_mode": view.get("fog_mode"),
        "self": view.get("self"),
        "others": view.get("others"),
        "diplomatic_inbox": list(inbox_messages)[-8:],
    }
    user_prompt = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return "\n".join(sys_parts), user_prompt


def _extract_json_object(raw_text: str) -> Dict[str, Any]:
    text = str(raw_text or "").strip()
    if not text:
        raise ValueError("LLM 返回空内容")
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S | re.I)
    candidate = fenced.group(1) if fenced else text
    if not candidate.startswith("{"):
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end > start:
            candidate = candidate[start : end + 1]
    parsed = json.loads(candidate)
    if not isinstance(parsed, dict):
        raise ValueError("LLM 顶层返回不是 JSON 对象")
    return parsed


def parse_brain_decision(tag: str, raw_text: str, date_raw: int) -> BrainDecision:
    """将大模型文本响应解析并校验为 `BrainDecision`（自动丢弃非法及宿主专用意图）。"""
    obj = _extract_json_object(raw_text)
    thought = str(obj.get("thought_summary") or "").strip()[:400]
    intents: List[StrategicIntent] = []
    for raw in obj.get("intents") or []:
        if not isinstance(raw, dict):
            continue
        kind = str(raw.get("kind") or "").strip()
        if kind not in COUNTRY_AI_INTENT_KINDS:
            continue
        params = raw.get("params") if isinstance(raw.get("params"), dict) else {}
        ttl = int(raw.get("ttl_days") or 30)
        prio = int(raw.get("priority") or 50)
        dedup = str(raw["dedup_key"]) if raw.get("dedup_key") else None
        intents.append(
            make_intent(
                tag,
                kind,
                params,
                issued_date_raw=int(date_raw or 0),
                ttl_days=max(1, min(365, ttl)),
                priority=max(0, min(100, prio)),
                dedup_key=dedup,
            )
        )
        if len(intents) >= 6:
            break

    msgs: List[Dict[str, Any]] = []
    for m in obj.get("diplomatic_messages") or []:
        if not isinstance(m, dict):
            continue
        to_tag = str(m.get("to") or "").strip().upper()
        content = str(m.get("content") or "").strip()[:300]
        if to_tag and content:
            msgs.append({"to": to_tag, "content": content})
        if len(msgs) >= 4:
            break
    return BrainDecision(intents=intents, thought_summary=thought, diplomatic_messages=msgs)


def _call_provider_text(
    spec: ModelSpec,
    system_prompt: str,
    user_prompt: str,
    http_post: HttpPostFn,
) -> str:
    env_name = spec.resolved_env_key()
    api_key = os.environ.get(env_name, "").strip() if env_name else ""
    if not api_key and spec.provider != "openai_compat":
        raise RuntimeError(f"缺少环境变量 {env_name}，无法调用 {spec.provider}")

    if spec.provider == "openai_compat":
        url = spec.base_url or _DEFAULT_URLS["openai_compat"]
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        body = {
            "model": spec.model,
            "temperature": spec.temperature,
            "max_tokens": spec.max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        resp = http_post(url, headers, body, spec.timeout_s)
        choices = resp.get("choices") or []
        if not choices:
            return ""
        msg = (choices[0] or {}).get("message") or {}
        content = str(msg.get("content") or "").strip()
        if content:
            return content
        # 兼容部分带思考链的模型在 token 紧缺时仅写回 reasoning_content 的场景
        return str(msg.get("reasoning_content") or "").strip()

    if spec.provider == "anthropic":
        url = spec.base_url or _DEFAULT_URLS["anthropic"]
        headers = {
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        }
        body = {
            "model": spec.model,
            "max_tokens": spec.max_tokens,
            "temperature": spec.temperature,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        resp = http_post(url, headers, body, spec.timeout_s)
        blocks = resp.get("content") or []
        texts = [str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
        return "\n".join(texts)

    if spec.provider == "gemini":
        tmpl = spec.base_url or _DEFAULT_URLS["gemini"]
        url = tmpl.format(model=spec.model)
        # 通过请求头 x-goog-api-key 鉴权，避免把密钥拼进 URL query 在错误日志中泄露
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        }
        body = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": spec.temperature,
                "maxOutputTokens": spec.max_tokens,
                "responseMimeType": "application/json",
            },
        }
        resp = http_post(url, headers, body, spec.timeout_s)
        cands = resp.get("candidates") or []
        parts = (((cands[0] or {}).get("content") or {}).get("parts") or []) if cands else []
        return "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))

    raise ValueError(f"不支持的模型 provider: {spec.provider!r}")


def _heuristic_decide(
    tag: str,
    view: Dict[str, Any],
    spec: ModelSpec,
    inbox: Sequence[Dict[str, Any]],
) -> BrainDecision:
    """零 Token 确定性启发式大脑（用于离线压测、无 Key 观演或兜底）。"""
    me = view.get("self") or {}
    econ = me.get("economy") or {}
    mil = me.get("military") or {}
    date_raw = int(view.get("date_raw") or 0)
    cq_len = int(econ.get("construction_queue_len") or 0)
    civ = int(econ.get("civilian_factories") or 0)
    mic = int(econ.get("military_factories") or 0)
    at_war = bool(mil.get("at_war"))

    intents: List[StrategicIntent] = []
    # 控制建造队列不要无限膨胀，确保 365 日长跑稳态运行
    if cq_len < 16:
        btype = "arms_factory" if (at_war or mic < civ) else "infrastructure"
        intents.append(
            make_intent(
                tag,
                "queue_construction",
                {"building": btype, "level": 1, "priority": 2},
                issued_date_raw=date_raw,
                ttl_days=21,
                priority=60,
                dedup_key=f"heur_build_{tag}_{date_raw // (24 * 14)}",
            )
        )

    msgs: List[Dict[str, Any]] = []
    others = view.get("others") or {}
    if others and (date_raw % (24 * 30) < 24 * 7):
        first_other = sorted(others.keys())[0]
        tone = "维持前线戒备" if at_war else "建议保持边境稳定"
        msgs.append({"to": first_other, "content": f"[{tag} 外交部] 致 {first_other}：{tone}。"})

    inbox_note = f"（已阅 {len(inbox)} 封外交电报）" if inbox else ""
    summary = (
        f"[{spec.display_label()}] {tag} 民工={civ} 军工={mic} 队列={cq_len} "
        f"{'战时扩军' if at_war else '和平基建'}{inbox_note}"
    )
    return BrainDecision(intents=intents, thought_summary=summary, diplomatic_messages=msgs)


def build_llm_brain(
    tag: str,
    spec: ModelSpec,
    *,
    inbox_fn: Optional[Callable[[str], List[Dict[str, Any]]]] = None,
    http_post: Optional[HttpPostFn] = None,
    fallback_to_heuristic: bool = False,
) -> BrainFn:
    """将 `ModelSpec` 封装为可直接挂载到 `CountryAgent` 的标准 `BrainFn`。"""
    norm_tag = str(tag).strip().upper()
    post_fn = http_post or _default_http_post

    def _brain(view: Dict[str, Any]) -> BrainDecision:
        inbox = inbox_fn(norm_tag) if callable(inbox_fn) else []
        if spec.provider == "heuristic":
            return _heuristic_decide(norm_tag, view, spec, inbox)
        sys_prompt, usr_prompt = build_strategy_prompt(
            view, persona=spec.persona, inbox_messages=inbox
        )
        try:
            raw_text = _call_provider_text(spec, sys_prompt, usr_prompt, post_fn)
            return parse_brain_decision(norm_tag, raw_text, int(view.get("date_raw") or 0))
        except (RuntimeError, ValueError, KeyError, OSError) as exc:
            if fallback_to_heuristic:
                dec = _heuristic_decide(norm_tag, view, spec, inbox)
                dec.thought_summary = f"[降级启发式:{exc}] {dec.thought_summary}"
                return dec
            raise

    return _brain
