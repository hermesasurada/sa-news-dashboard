#!/bin/bash
# 수집 제외 규칙 주간 자동 갱신(2026-12-23 사용자 지시) — 모델은 sa 설정 창 '수집 제외 판단'. 출력은 크론이 텔레그램으로 보낸다.
PY=/Users/yhandhs/projects/sa-news/venv/bin/python3
[ -x "$PY" ] || PY=python3
exec "$PY" /Users/yhandhs/projects/sa-news/scripts/sa_filter_update.py
