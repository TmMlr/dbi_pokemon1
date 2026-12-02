#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .runtime/mongo
exec mongod --dbpath "$PWD/.runtime/mongo" --bind_ip 127.0.0.1 --port "${MONGO_PORT:-27017}" --logpath "$PWD/.runtime/mongo.log"
