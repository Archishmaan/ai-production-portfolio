#!/bin/sh
# Create .env from .env.example, giving every "change-me" its own random value.
set -eu
cd "$(dirname "$0")/.."
[ -f .env ] && { echo ".env already exists, leaving it alone"; exit 0; }
umask 077
while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in
    *=change-me) printf '%s=%s\n' "${line%%=*}" "$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')" ;;
    *) printf '%s\n' "$line" ;;
  esac
done < .env.example > .env
echo "Created .env with random local values"
