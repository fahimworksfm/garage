#!/usr/bin/env bash
# Rebuilds public/vendor/three.bundle.js (three.js + WebGPU renderer + glTF/Draco loaders, one minified file)
# and copies the matching Draco decoder. Run from this folder.
set -euo pipefail
npm install --no-audit --no-fund --no-save three@0.187.0 esbuild@0.25.10
npx esbuild entry.js --bundle --minify --format=iife --target=es2020 --legal-comments=none \
  --define:import.meta.url=location.href --outfile=../public/vendor/three.bundle.js
cp node_modules/three/examples/jsm/libs/draco/gltf/* ../public/vendor/draco/
echo "Done. Bump ?v= on the three.bundle.js script tag in public/index.html."
