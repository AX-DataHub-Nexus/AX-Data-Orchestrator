#!/bin/sh
# backup.py runs `$COMPOSE exec -T postgres sh -c CMD`; prodsim sends that to its own throwaway Postgres container.
[ "$1" = exec ] && [ "$2" = -T ] && [ "$3" = postgres ] || { echo "compose-shim: unsupported: $*" >&2; exit 2; }
shift 3
exec docker exec -i zz-prodsim-pg "$@"
