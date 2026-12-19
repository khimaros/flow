#!/usr/bin/env bash
# resolve the release version from a git ref, for the release workflow.
#
# usage:
#   scripts/release-version.sh [REF_TYPE] [REF_NAME]
#
# REF_TYPE  "tag" or "branch" (default: $GITHUB_REF_TYPE)
# REF_NAME  the ref itself, eg v0.6.0 (default: $GITHUB_REF_NAME)
#
# prints is_release/version/prerelease as key=value lines, the form github
# actions reads from $GITHUB_OUTPUT. a non-tag ref is not an error: it reports
# is_release=false so a branch build still produces artifacts, just no release.
#
# a tag that disagrees with Cargo.toml is an error. bundle-release.sh names
# tarballs from Cargo.toml and --version uses CARGO_PKG_VERSION, so both must
# stay in sync with the pushed tag. set CARGO_MANIFEST to point at a different
# manifest (the tests do this).

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MANIFEST="${CARGO_MANIFEST:-$ROOT/Cargo.toml}"

REF_TYPE="${1:-${GITHUB_REF_TYPE:-}}"
REF_NAME="${2:-${GITHUB_REF_NAME:-}}"

# ::error:: renders as an annotation on the run, and is plain enough elsewhere
die() { echo "::error::$*" >&2; exit 1; }

if [[ "$REF_TYPE" != "tag" ]]; then
    echo "is_release=false"
    exit 0
fi

[[ "$REF_NAME" =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]] \
    || die "$REF_NAME is not a vMAJOR.MINOR.PATCH tag"

VERSION="${REF_NAME#v}"

# same expression bundle-release.sh uses, so the two cannot drift
CARGO_VERSION="$(grep -m1 '^version' "$MANIFEST" | sed -E 's/.*"([^"]+)".*/\1/')"

[[ "$VERSION" == "$CARGO_VERSION" ]] \
    || die "tag $REF_NAME does not match version $CARGO_VERSION in Cargo.toml -- run \`make bump VERSION=$VERSION\`, commit, then move the tag"

# a prerelease carries a suffix, eg v0.6.0-rc1
if [[ "$VERSION" == *-* ]]; then PRERELEASE=true; else PRERELEASE=false; fi

echo "is_release=true"
echo "version=$VERSION"
echo "prerelease=$PRERELEASE"
