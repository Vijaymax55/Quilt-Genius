#!/usr/bin/env bash
# Rebuild app/static/vendor/codemirror.js from tools/editor/editor-entry.js.
# Only needed when changing the editor; the built bundle is committed, so running Quilt needs no Node.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
BUILD="$(mktemp -d)"
cp "$ROOT/tools/editor/editor-entry.js" "$BUILD/"
cd "$BUILD"
npm init -y >/dev/null
npm install --silent --no-audit --no-fund esbuild@0.25 @codemirror/state@6 @codemirror/view@6 @codemirror/commands@6 \
  @codemirror/language@6 @codemirror/lang-python@6 @lezer/highlight@1
npx esbuild editor-entry.js --bundle --format=esm --minify --target=es2019 --outfile="$ROOT/app/static/vendor/codemirror.js"
rm -rf "$BUILD"
echo "built app/static/vendor/codemirror.js"
