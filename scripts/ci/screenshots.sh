#!/usr/bin/env bash
# Takes the pictures of the documentation in a disposable stack, so the demo you are using is never touched.
set -euo pipefail
# shellcheck source=scripts/ci/common.sh
. "$(dirname "$0")/common.sh"
export MEDIA=/artifacts/media

rm -rf "$MEDIA"
mkdir -p "$MEDIA"
start_seeded_server dockclaim_screenshots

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
