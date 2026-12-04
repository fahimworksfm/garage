#!/usr/bin/env bash
# Upload the page files into the STATIC KV namespace. Usage: ./upload-static.sh --local | --remote
set -euo pipefail
cd "$(dirname "$0")/public"
for f in index.html sw.js manifest.webmanifest icons/*.png vendor/*.js models/*.glb vendor/draco/* bays/*.jpg; do
  npx wrangler kv key put --binding STATIC "/$f" --path "$f" "$1" >/dev/null
  echo "uploaded /$f"
done
