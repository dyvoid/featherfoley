#!/bin/sh
# Runs the checks CI runs, with CI's own commands, so a change that passes here passes there.
# scripts/check.ps1 is the same for PowerShell: keep the two in step.
#
#   sh scripts/check.sh [--full] [pickup] [backend] [web] [e2e]
#
# No group named runs them all. Without --full only the static checks run (lint, format, types,
# the web build); --full adds the pytest and Playwright suites. Stops at the first failing step
# and names it. CI's jobs call this script with their group and --full.
#
# On a machine that is not Linux, mypy also runs as if on Linux (CI's platform), so a
# platform-only API (Windows junctions, say) fails here too. Outside CI (no UV_NO_SYNC), uv runs
# with the dev extra so the tools are installed; e2e reads PW_CHROMIUM_PATH as Playwright does.
set -u
cd "$(dirname "$0")/.." || exit 1

full=0
groups=""
for arg in "$@"; do
	case "$arg" in
	--full) full=1 ;;
	pickup | backend | web | e2e) groups="$groups $arg" ;;
	*)
		echo "Unknown argument: $arg (use --full, pickup, backend, web, e2e)" >&2
		exit 2
		;;
	esac
done
[ -n "$groups" ] || groups="pickup backend web e2e"

if [ -n "${UV_NO_SYNC:-}" ]; then uv="uv run"; else uv="uv run --extra dev"; fi

# step <name> <command...>: runs it from the repo root; on failure says which step and exits.
step() {
	name="$1"
	shift
	echo "==> $name"
	if ! "$@"; then
		echo "FAILED: $name" >&2
		exit 1
	fi
}

in_web() { (cd web && "$@"); }

for group in $groups; do
	case "$group" in
	pickup)
		step "PICKUP.md size and sections" sh scripts/check-pickup.sh
		;;
	backend)
		step "Ruff" $uv ruff check backend tests
		step "Black" $uv black --check backend tests
		step "Mypy" $uv mypy backend tests
		if [ "$(uname -s)" != "Linux" ]; then
			step "Mypy as on Linux (CI)" $uv mypy --platform linux --cache-dir .mypy_cache/linux backend tests
		fi
		[ "$full" = 1 ] && step "Pytest" $uv pytest -p no:cacheprovider
		;;
	web)
		step "Web type check and build" in_web npm run build
		;;
	e2e)
		step "E2E type check" in_web npm run typecheck:e2e
		[ "$full" = 1 ] && step "E2E suite" in_web npm run test:e2e
		;;
	esac
done
echo "All checks passed."
