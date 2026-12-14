#!/usr/bin/env bash
# Build wolfi/recipes into wolfi/packages/<arch>, a local apk repository on top of Wolfi.
#
#   wolfi/scripts/build.sh bootc            one recipe (its in-repo dependencies must be built)
#   wolfi/scripts/build.sh --all            every recipe, dependencies first (scripts/order.py)
#   wolfi/scripts/build.sh --changed FILE…  changed recipes and every recipe that needs them
#
# melange runs in a container (podman, or docker when CONTAINER=docker) with bubblewrap inside,
# which needs --privileged. The signing key is wolfi/tunaos-wolfi.rsa, made on first use and never
# committed: a PR build signs with a throwaway key, and the publish workflow makes its own and
# ships the public half inside the repository it pushes (consumers pin that by digest).
# apk finds the verifying key by the signing key's file name, so the name is specific to this
# repository: /etc/apk/keys/tunaos-wolfi.rsa.pub in a consumer.
set -euo pipefail
cd "$(dirname "$0")/.."
CONTAINER="${CONTAINER:-podman}"
ARCH="${ARCH:-x86_64}"
# melange v0.x, pinned by digest (the same digest Construct-Linux/os builds with).
MELANGE="cgr.dev/chainguard/melange@sha256:3285b57ff3d6f241993f181c1cb154a590ec3ade8c3f6d987686b42693d27afe"
WOLFI=(--repository-append https://packages.wolfi.dev/os --keyring-append https://packages.wolfi.dev/os/wolfi-signing.rsa.pub)
SUDO=()
[[ $CONTAINER == podman && $(id -u) != 0 ]] && SUDO=(sudo)
run() { "${SUDO[@]}" "$CONTAINER" run --rm -v "$PWD:/work" -w /work "$@"; }

case "${1:-}" in
--all) mapfile -t names < <(python3 scripts/order.py) ;;
--changed) shift; mapfile -t names < <(python3 scripts/order.py ${SEEDED:+--seeded} --changed "$@") ;;
# Sign a seed in packages/ with this run's key and build nothing (wolfi-publish.yml).
--resign) SEEDED=1; names=() ;;
'' | -h | --help) sed -n 2,11p "$0"; exit 2 ;;
*) names=("$@") ;;
esac
((${#names[@]})) || [[ -n ${SEEDED:-} ]] || { echo "nothing to build"; exit 0; }

mkdir -p "packages/$ARCH" .cache/apk logs
[[ -f tunaos-wolfi.rsa ]] || run "$MELANGE" keygen tunaos-wolfi.rsa

# A seed repository (SEEDED=1: CI copies main's last green packages into packages/) was signed
# with another run's throwaway key under the same file name, and apk finds a key by that name.
# Prune packages not made by the current recipes, then sign the remaining seed with this run's
# key, so deleted recipes and old versions never stay in the repository.
if [[ -n ${SEEDED:-} ]]; then
	declare -A expected=()
	expected_list=$(python3 scripts/order.py --expected)
	while IFS= read -r apk; do
		[[ -n $apk ]] && expected["$apk"]=1
	done <<< "$expected_list"
	shopt -s nullglob
	for path in "packages/$ARCH"/*.apk; do
		apk=${path##*/}
		if [[ -z ${expected["$apk"]+set} ]]; then
			echo "Pruning stale package: $apk"
			"${SUDO[@]}" rm -f "$path"
		fi
	done
	shopt -u nullglob
	if compgen -G "packages/$ARCH/*.apk" >/dev/null; then
		run "$MELANGE" sign --signing-key tunaos-wolfi.rsa packages/"$ARCH"/*.apk
		run "$MELANGE" index --signing-key tunaos-wolfi.rsa -o "packages/$ARCH/APKINDEX.tar.gz" packages/"$ARCH"/*.apk
	else
		"${SUDO[@]}" rm -f "packages/$ARCH/APKINDEX.tar.gz"
	fi
fi

# KEEP_GOING=1 (CI): a recipe that fails to build or test loses its packages and the run goes
# on with the rest, then fails at the end. One flaky source download (a 503 from
# freedesktop.org, main run 47130871673) otherwise threw away hours of other recipes.
failed=()
skipped=()
# BUDGET_MINUTES (CI): start no new recipe after this many minutes. A job that hits its own
# timeout is cancelled, and a cancelled job uploads nothing, so every package it built is lost.
# Stopping early fails the step normally, and the artifact keeps what was built.
started=$SECONDS
evicted=
for name in "${names[@]}"; do
	[[ -f recipes/$name.yaml ]] || { echo "no recipe: $name" >&2; exit 1; }
	# A recipe that is about to be built loses its seeded packages first, so a
	# failed or budget-skipped rebuild leaves the recipe with no package (the
	# next run builds it again) instead of silently keeping the old build
	# under the same file name (#1175).
	if [[ -n ${SEEDED:-} ]]; then
		recipe_apks=$(python3 scripts/order.py --apks-for "$name")
		for apk in $recipe_apks; do
			if [[ -f "packages/$ARCH/$apk" ]]; then
				echo "Evicting seeded package before rebuild: $apk"
				"${SUDO[@]}" rm -f "packages/$ARCH/$apk"
				evicted=1
			fi
		done
	fi
	if [[ -n ${BUDGET_MINUTES:-} ]] && (((SECONDS - started) / 60 >= BUDGET_MINUTES)); then
		skipped+=("$name")
		continue
	fi
	marker=$(mktemp)
	local_repo=()
	[[ -f packages/$ARCH/APKINDEX.tar.gz ]] &&
		local_repo=(--repository-append /work/packages --keyring-append /work/tunaos-wolfi.rsa.pub)
	echo "::group::melange build $name"
	run --privileged "$MELANGE" build "recipes/$name.yaml" --arch "$ARCH" --runner bubblewrap \
		--signing-key tunaos-wolfi.rsa "${WOLFI[@]}" "${local_repo[@]}" \
		--out-dir /work/packages --apk-cache-dir /work/.cache/apk 2>&1 | tee "logs/$name.log" &&
		ok=1 || ok=
	echo "::endgroup::"
	if [[ -n $ok ]]; then
		echo "::group::melange test $name"
		run --privileged "$MELANGE" test "recipes/$name.yaml" --arch "$ARCH" --runner bubblewrap \
			"${WOLFI[@]}" --repository-append /work/packages --keyring-append /work/tunaos-wolfi.rsa.pub \
			--apk-cache-dir /work/.cache/apk 2>&1 | tee -a "logs/$name.log" || ok=
		echo "::endgroup::"
	fi
	if [[ -z $ok ]]; then
		[[ -n ${KEEP_GOING:-} ]] || { rm -f "$marker"; exit 1; }
		echo "::error::$name failed; its packages from this run are removed"
		failed+=("$name")
		# Packages this recipe wrote in this run: newer than the marker.
		find "packages/$ARCH" -name '*.apk' -newer "$marker" -print0 | "${SUDO[@]}" xargs -0 -r rm -f
		if compgen -G "packages/$ARCH/*.apk" >/dev/null; then
			run "$MELANGE" index --signing-key tunaos-wolfi.rsa -o "packages/$ARCH/APKINDEX.tar.gz" packages/"$ARCH"/*.apk
		fi
	fi
	rm -f "$marker"
done
# A failed or skipped rebuild leaves its recipe evicted above; keep the
# index describing only the packages that remain.
if [[ -n $evicted ]]; then
	if compgen -G "packages/$ARCH/*.apk" >/dev/null; then
		run "$MELANGE" index --signing-key tunaos-wolfi.rsa -o "packages/$ARCH/APKINDEX.tar.gz" packages/"$ARCH"/*.apk
	else
		"${SUDO[@]}" rm -f "packages/$ARCH/APKINDEX.tar.gz"
	fi
fi
"${SUDO[@]}" chown -R "$(id -u):$(id -g)" packages logs .cache tunaos-wolfi.rsa tunaos-wolfi.rsa.pub 2>/dev/null || true
ls -l "packages/$ARCH"
if ((${#skipped[@]})); then
	echo "::error::time budget of ${BUDGET_MINUTES} min reached; not built: ${skipped[*]}" >&2
fi
if ((${#failed[@]})); then
	echo "failed recipes: ${failed[*]}" >&2
fi
if ((${#failed[@]} + ${#skipped[@]})); then
	exit 1
fi
