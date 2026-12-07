#!/bin/sh
# Fails if PICKUP.md outgrows its cap or grows sections it should not have.
# The file itself advertises 40 lines; 60 is the enforced ceiling, as leeway.
f="${1:-PICKUP.md}"
max=60
n=$(tr -d '\r' < "$f" | wc -l)
if [ "$n" -gt "$max" ]; then
	echo "PICKUP.md is $n lines (max $max). Move detail to an ADR or docs/architecture/ and link it." >&2
	exit 1
fi
bad=$(tr -d '\r' < "$f" | grep -E '^#{2,} ' | grep -v -E '^## (Next task|Open work|Open questions)$')
if [ -n "$bad" ]; then
	echo "PICKUP.md allows only: Next task, Open work, Open questions. Found:" >&2
	echo "$bad" >&2
	exit 1
fi
