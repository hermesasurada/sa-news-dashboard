# SA News Dashboard — 배포/운영 구성

코드는 이 repo에 있지만, **실제 파이프라인을 굴리는 글루(cron 셔임·스케줄)** 는
hermes gateway 쪽에 있습니다. 머신 재구성/이전 시 이 문서로 복원합니다.

## 구성 요소
| 구분 | 위치 |
|---|---|
| 코드 | `~/projects/sa-news/` (이 repo) |
| 실행 셔임(활성) | `~/.hermes/scripts/sa_{collect,publish,purge}.sh` |
| 셔임 버전관리 사본 | `deploy/hermes-scripts/` (이 디렉토리) — 활성본과 동기 유지 |
| 스케줄 | hermes cron (`hermes cron list`) |
| 웹서버 | launchd `com.user.sa-dashboard` (port 8181) |
| Python | `~/projects/sa-news/venv/bin/python3` (collect/publish/purge 모두 venv 통일) |
| 상태 확인 | `GET http://127.0.0.1:8181/api/health` |

## cron 작업 (hermes)
| name | 스케줄 | 셔임 | 모드 |
|---|---|---|---|
| sa-collect | `0,30 * * * *` (30분마다) | sa_collect.sh | no-agent, deliver=local |
| sa-publish | `10,40 * * * *` (collect +10분) | sa_publish.sh → `sa_summarize_claude.py --batch 10` | no-agent, deliver=local |
| sa-purge | `30 3 * * *` (매일 03:30) | sa_purge.sh → `sa_purge_deleted.py --days 30` | no-agent, deliver=local |
| sa-filter-update | `15 8 * * 1` (월 08:15) | sa_filter_update.sh → `sa_filter_update.py` | no-agent, deliver=텔레그램 |

- collect → publish 순서 전제(collect가 10분 내 완료). 각 잡은 `fcntl` 단일 인스턴스 락으로
  틱 겹침을 방지(`scripts/sa_lock.py`) — 이전 배치가 돌고 있으면 다음 틱은 skip.
- no-agent + deliver=local: **스크립트 stdout이 곧 전달 페이로드**. 요약/진단 출력은
  stdout(사람이 볼 요약) vs stderr(오류/skip)로 분리. purge는 0건이면 무음.
- collect/publish 종료코드: `0` 성공·처리할 항목 없음, `1` DB·메일 조회 등 인프라 실패,
  `2` 일부 항목 실패가 기록됐지만 나머지 배치는 계속 처리됨.

## 셔임 재등록 (복원 시)
```bash
# 1. 셔임 배치
cp deploy/hermes-scripts/*.sh ~/.hermes/scripts/ && chmod +x ~/.hermes/scripts/sa_*.sh
# 2. cron 등록
hermes cron create "0,30 * * * *" --name sa-collect --script sa_collect.sh --no-agent --deliver local
hermes cron create "10,40 * * * *" --name sa-publish --script sa_publish.sh --no-agent --deliver local
hermes cron create "30 3 * * *"    --name sa-purge   --script sa_purge.sh   --no-agent --deliver local
hermes cron create "15 8 * * 1"    --name sa-filter-update --script sa_filter_update.sh --no-agent --deliver telegram:<chat_id>
```

## 셔임 변경 시
활성본(`~/.hermes/scripts/`)을 고치면 **반드시 `deploy/hermes-scripts/`에도 반영**해 동기 유지.

## 배포 후 확인

```bash
venv/bin/python3 -m unittest discover -s tests -v
node tests/test_app_utils.js
curl -fsS http://127.0.0.1:8181/api/health
```

서버는 인증 계층이 없으므로 launchd bind 주소와 Tailscale ACL을 함께 확인한다.
