"""요약 모델 설정 — 대시보드 설정(톱니) 팝업이 저장하고 요약 파이프라인이 읽는다.

wm의 요약 모델 설정을 옮겼다(2026-09-26 사용자 지시). 모델 목록은 다른 서비스처럼
공용 LLM 카탈로그(hermes-llm-log/llm_catalog)의 Claude·GPT(Codex)·Grok·Gemini(API 키) 모델이다.
요약 슬롯(칸마다 모델+추론, 1~5칸, 2026-10-12 사용자 지시)을 '라운드로빈'으로 돈다 —
기사 id로 시작 슬롯을 돌려 나눠 맡고, 실패하면 나머지 모델이 한 번씩 받는다. 기본값은 Grok 4.7 한 칸. 저장은 sa_news.db의 app_settings
('summary_config'). 어떤 이유로든 읽지 못하면 기본값으로 요약을 계속한다.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone

# Shared metadata; service execution policy remains local.
import sys as _catalog_sys
from pathlib import Path as _CatalogPath
_CATALOG_DIR = str(_CatalogPath.home() / "projects/hermes-llm-log")
if _CATALOG_DIR not in _catalog_sys.path:
    _catalog_sys.path.append(_CATALOG_DIR)
try:
    import llm_catalog
except Exception:  # noqa: BLE001 — 카탈로그는 부가 정보, 없어도 설정은 동작한다
    llm_catalog = None

import db

SETTINGS_KEY = "summary_config"
FILTER_KEY = "filter_config"      # 제외 규칙 주간 갱신 모델(2026-12-23 사용자 지시, auto_filter.update) — 칸 순서대로 폴백
JUDGE_KEY = "judge_config"        # 수집 필터링 모델(2026-12-24 사용자 지시, auto_filter.price_only) — 칸 순서대로 폴백
PROVIDERS = ("claude", "codex", "grok", "gemini")   # gemini = API 키(2026-11-16 사용자 지시)
MODEL_KEYS = {"claude": "claude_model", "codex": "codex_model", "grok": "grok_model", "gemini": "gemini_model"}
# 요약 슬롯(2026-10-12 사용자 지시, wm·yt와 같은 방식): 칸마다 모델+추론, 1~5칸.
# 같은 제공사·같은 모델을 여러 칸에 둘 수 있다(그만큼 자주 시작 모델이 된다).
MIN_SLOTS, MAX_SLOTS = 1, 5
DEFAULT_SLOTS = [{"model": "grok-4.7", "effort": "default"}]
_KEY_DEFAULTS = {SETTINGS_KEY: DEFAULT_SLOTS,
                 **{key: [{"model": "claude-opus-5-6", "effort": "default"}, {"model": "gpt-6.2-sol", "effort": "default"}]
                    for key in (FILTER_KEY, JUDGE_KEY)}}
_FAMILY_DEFAULTS = {"claude": "claude-opus-5-5", "codex": "gpt-6-sol", "grok": "grok-4.7",
                    "gemini": "gemini-4-hydrogen"}
FALLBACK_LEVELS = ("default", "low", "medium", "high")
# 카탈로그를 못 읽을 때만 쓰는 최소 목록(설정 화면이 비지 않게)
_FALLBACK_MODELS = {"claude": [("claude-opus-5-5", "Opus 5.5")], "codex": [("gpt-6-sol", "GPT 6 Sol")],
                    "grok": [("grok-4.7", "Grok 4.7")], "gemini": [("gemini-4-hydrogen", "Gemini 4 Hydrogen")]}


def _ensure(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS app_settings (
        key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)""")


def family(model: str) -> str:
    """모델 ID → 호출할 계열(claude/codex/grok CLI, gemini API). 카탈로그가 알면 카탈로그, 모르면 ID 접두어."""
    if llm_catalog:
        try:
            entry = llm_catalog.resolve(model)
            if entry and entry.get("provider") in PROVIDERS:
                return entry["provider"]
        except Exception:
            pass
    m = str(model or "").strip().lower()
    if m.startswith("grok"):
        return "grok"
    if m.startswith("gemini"):
        return "gemini"
    if m.startswith(("gpt", "codex")):
        return "codex"
    return "claude"


def model_options(config: dict | None = None) -> list[dict]:
    """설정 팝업의 모델 목록 — 카탈로그에서 켜진 모델 + 지금 슬롯에 저장된 모델(비활성이어도 보존)."""
    cfg = config or DEFAULT_CONFIG
    saved = [s["model"] for s in cfg.get("slots") or []]
    out = []
    for provider in PROVIDERS:
        current = [m for m in saved if family(m) == provider]
        items = None
        if llm_catalog:
            try:
                items = llm_catalog.options(provider, selected=current)
            except Exception:
                items = None
        if items is None:
            items = [{"value": v, "label": label, "provider": provider,
                      "reasoning": list(FALLBACK_LEVELS), "enabled": True}
                     for v, label in _FALLBACK_MODELS[provider]]
        # 카탈로그 장애 중에도 지금 저장된 모델은 목록에 남긴다 — 빠지면 화면이 실제 실행
        # 모델과 다른 모델을 보여 준다(Astra 검토, 2026-09-26).
        for m in current:
            if all(o["value"] != m for o in items):
                items.insert(0, {"value": m, "label": m, "provider": provider,
                                 "reasoning": list(FALLBACK_LEVELS), "enabled": True})
        out.extend(dict(o, provider=provider) for o in items)
    return out


_PROVIDER_LABELS = {"claude": "Anthropic", "codex": "OpenAI", "grok": "xAI", "gemini": "Google", "local": "로컬 LLM"}


def selector_options(options: list[dict]) -> list[dict]:
    """화면으로 보내는 모델 목록 — 공용 순서(제공사 묶음 > 등급·버전)와 provider_label(2026-11-16 사용자 지시).

    화면용으로만 쓴다(검증·실행에는 model_options 그대로). 카탈로그가 없거나 실패하면 받은 순서
    그대로 제공사 이름만 붙인다.
    """
    try:
        return llm_catalog.selector_options(options)
    except Exception:  # noqa: BLE001 — llm_catalog가 None이거나 옛 버전이어도 설정 창은 열린다
        labels = getattr(llm_catalog, "PROVIDERS", None) or _PROVIDER_LABELS
        return [dict(o, provider_label=labels.get(o.get("provider"), o.get("provider") or "기타")) for o in options]


def reasoning_options() -> list[dict]:
    if llm_catalog:
        try:
            return llm_catalog.reasoning_options()
        except Exception:
            pass
    names = {"default": "모델 기본값", "low": "낮음", "medium": "보통", "high": "높음"}
    return [{"value": v, "label": names[v]} for v in FALLBACK_LEVELS]


def _normalize_slots(raw_slots) -> list[dict]:
    out = []
    for item in raw_slots if isinstance(raw_slots, list) else []:
        if not isinstance(item, dict):
            continue
        model = str(item.get("model") or "").strip()
        if model:
            out.append({"model": model, "effort": str(item.get("effort") or "default").strip() or "default"})
    return out[:MAX_SLOTS]


def _legacy_slots(raw: dict) -> list[dict]:
    """옛 저장값(제공사 순번 + 제공사별 모델·추론, 2026-10-12 이전)을 슬롯으로 옮긴다."""
    levels = raw.get("reasoning") if isinstance(raw.get("reasoning"), dict) else {}
    slots = []
    for p in dict.fromkeys(p for p in raw.get("providers") or [] if p in PROVIDERS):
        model = raw.get(MODEL_KEYS[p])
        model = model.strip() if isinstance(model, str) and model.strip() else _FAMILY_DEFAULTS[p]
        slots.append({"model": model, "effort": str(levels.get(p) or "default")})
    return slots


def _with_family_fields(cfg: dict) -> dict:
    """옛 필드(providers·*_model·reasoning)를 슬롯에서 만들어 둔다 — 읽기 호환용."""
    firsts: dict = {}
    for slot in cfg["slots"]:
        firsts.setdefault(family(slot["model"]), slot)
    cfg["providers"] = list(firsts)
    for p in PROVIDERS:
        cfg[MODEL_KEYS[p]] = firsts[p]["model"] if p in firsts else _FAMILY_DEFAULTS[p]
    cfg["reasoning"] = {p: (firsts[p]["effort"] if p in firsts else "default") for p in PROVIDERS}
    return cfg


DEFAULT_CONFIG = _with_family_fields({"slots": json.loads(json.dumps(DEFAULT_SLOTS))})


def normalize(raw, key: str = SETTINGS_KEY) -> dict:
    """저장값을 형식에 맞춘다. 슬롯이 없으면 옛 형식을 슬롯으로 옮긴다. 비면 기본값."""
    slots = []
    if isinstance(raw, dict):
        slots = _normalize_slots(raw.get("slots")) if "slots" in raw else _legacy_slots(raw)
    if len(slots) < MIN_SLOTS:
        slots = json.loads(json.dumps(_KEY_DEFAULTS[key]))
    return _with_family_fields({"slots": slots})


def validate(raw, current: dict | None = None) -> str | None:
    """POST 본문 검사 — 문제가 있으면 사유. 이미 저장돼 있던 조합은 카탈로그에서 빠져도 통과."""
    if not isinstance(raw, dict):
        return "설정 형식이 잘못됐습니다"
    slots = raw.get("slots")
    if not isinstance(slots, list) or not (MIN_SLOTS <= len(slots) <= MAX_SLOTS):
        return f"모델 슬롯은 {MIN_SLOTS}~{MAX_SLOTS}개여야 합니다"
    current = current or {}
    saved = [{"model": s["model"], "effort": s["effort"]} for s in current.get("slots") or []]
    options = model_options(current)
    for slot in slots:
        if not isinstance(slot, dict) or not str(slot.get("model") or "").strip():
            return "슬롯 형식이 잘못됐습니다"
        model, effort = str(slot["model"]).strip(), str(slot.get("effort") or "default")
        if {"model": model, "effort": effort} in saved:
            continue
        option = next((o for o in options if o["value"] == model), None)
        if not option or not option.get("enabled", True):
            return f"선택할 수 없는 모델입니다: {model}"
        if effort not in option["reasoning"]:
            return f"{option['label']}는 추론 수준 {effort}를 지원하지 않습니다"
    return None


def load(key: str = SETTINGS_KEY) -> dict:
    """저장된 설정. SA_SUMMARY_CONFIG_IGNORE_DB=1(테스트)이거나 못 읽으면 기본값."""
    if os.environ.get("SA_SUMMARY_CONFIG_IGNORE_DB"):
        return normalize(None, key)
    try:
        with db.get_conn() as conn:
            _ensure(conn)
            row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return normalize(json.loads(row[0]) if row else None, key)
    except Exception:
        return normalize(None, key)


def save(raw, key: str = SETTINGS_KEY) -> dict:
    cfg = normalize(raw, key)
    with db.get_conn() as conn:
        _ensure(conn)
        conn.execute(
            """INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
            (key, json.dumps(cfg, ensure_ascii=False),
             datetime.now(timezone.utc).isoformat(timespec="seconds")))
        conn.commit()
    return cfg
