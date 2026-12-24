#!/usr/bin/env bash
# Takes the pictures of the documentation in a disposable stack, so the demo you are using is never touched.
set -euo pipefail
# shellcheck source=scripts/ci/common.sh
. "$(dirname "$0")/common.sh"
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
DB=dockclaim_screenshots
export DEMO_PASSWORD=screenshots MEDIA=/artifacts/media BASE_URL=http://localhost:8069

rm -rf "$MEDIA"
mkdir -p "$MEDIA"
fresh_database "$DB"
run_odoo -d "$DB" -i dock_claim --without-demo=True --stop-after-init --log-level=error
odoo_shell -d "$DB" < "$ROOT/demo/seed.py"

run_odoo -d "$DB" --max-cron-threads=0 --log-level=warn &
server=$!
trap 'kill "$server"' EXIT
curl --silent --fail --retry 60 --retry-delay 1 --retry-all-errors "$BASE_URL/web/health" >/dev/null

python3 -u "$ROOT/scripts/ci/screenshots.py"

pdftoppm -r 90 -png -singlefile "$MEDIA/sample-claim-notice.pdf" "$MEDIA/claim-notice"
# One silent film out of the part of every role. The first half second is the page loading.
filters="" inputs=()
count=0
for part in "$MEDIA"/film-*.webm; do
    inputs+=(-ss 0.5 -i "$part")
    filters+="[$count:v]fps=12,scale=1280:800,setsar=1[v$count];"
    count=$((count + 1))
done
chain=$(seq -f '[v%g]' -s '' 0 $((count - 1)))
ffmpeg -loglevel error -y "${inputs[@]}" -filter_complex "$filters${chain}concat=n=$count:v=1[film]" -map '[film]' \
    -c:v libx264 -preset slow -crf 30 -pix_fmt yuv420p -movflags +faststart -an "$MEDIA/main-flow.mp4"
rm "$MEDIA"/film-*.webm
ls -l "$MEDIA"
