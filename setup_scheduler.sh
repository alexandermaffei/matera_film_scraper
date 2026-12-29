#!/bin/bash
# Crea (o aggiorna) il job Cloud Scheduler che avvia il workflow Telegram
# lunedì e giovedì alle 8:00 ora di Roma, poi fa un invio di prova.
# Il token GitHub viene chiesto a schermo: non viene salvato in nessun file.
set -euo pipefail

JOB=telegram-cinema
REPO=alexandermaffei/matera_film_scraper
FLAGS=(--project=matera-explorer-pass --account=materacitypass2024@gmail.com --location=europe-west1)
URI="https://api.github.com/repos/$REPO/actions/workflows/telegram-weekly.yml/dispatches"

read -r -s -p "Incolla il token GitHub e premi Invio (resta invisibile): " TOKEN
echo
[[ "$TOKEN" == github_pat_* ]] || { echo "Non sembra un token fine-grained (deve iniziare con github_pat_)."; exit 1; }

HEADERS="Authorization=Bearer $TOKEN,Accept=application/vnd.github+json,Content-Type=application/json,User-Agent=cloud-scheduler"
COMMON=(--schedule="0 8 * * 1,4" --time-zone="Europe/Rome" --uri="$URI" --http-method=POST --message-body='{"ref":"main"}')

if gcloud scheduler jobs describe "$JOB" "${FLAGS[@]}" >/dev/null 2>&1; then
  gcloud scheduler jobs update http "$JOB" "${FLAGS[@]}" "${COMMON[@]}" --update-headers="$HEADERS" >/dev/null
else
  gcloud scheduler jobs create http "$JOB" "${FLAGS[@]}" "${COMMON[@]}" --headers="$HEADERS" >/dev/null
fi
echo "Job pronto: lunedì e giovedì alle 8:00 (Europe/Rome)."

START=$(date -u +%Y-%m-%dT%H:%M:%SZ)
gcloud scheduler jobs run "$JOB" "${FLAGS[@]}" >/dev/null
echo "Prova avviata, controllo GitHub..."
for _ in $(seq 1 12); do
  sleep 5
  RUN=$(curl -s "https://api.github.com/repos/$REPO/actions/runs?event=workflow_dispatch&per_page=1" \
    | python3 -c 'import json,sys; r=json.load(sys.stdin).get("workflow_runs",[]); print(r[0]["created_at"] if r else "")')
  if [[ -n "$RUN" && ! "$RUN" < "$START" ]]; then
    echo "OK: il workflow è partito. Tra un paio di minuti ti arriva il messaggio su Telegram."
    exit 0
  fi
done
echo "Il workflow non è partito: di solito manca al token il permesso 'Actions: Read and write'."
exit 1
