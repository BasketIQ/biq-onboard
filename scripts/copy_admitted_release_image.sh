#!/usr/bin/env bash
# Copy one admitted staging digest and verify the production tag resolves to it.
set -euo pipefail

service="$1"
digest="$2"
test "$service" = biq-onboard || exit 1
[[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]] || exit 1
case "$(uname -s)_$(uname -m)" in
  Darwin_arm64) checksum=ae30b28498de3e1ac51a37042eab46116ec70d86aa9d10431a1fbde35b9918b9 ;;
  Darwin_x86_64) checksum=5c9ad72fff8e92466e6162274fda18a59d16629025c3f1eb43cb3de494cbddc5 ;;
  Linux_aarch64) checksum=fc0515857bc38e4ddd2d37a5ab03fb5959449c7b2d4ad759bcc1174ac0cad91b ;;
  Linux_x86_64) checksum=c1d593d01551f2c9a3df5ca0a0be4385a839bd9b86d4a76e18d7b17d16559127 ;;
  *) echo "Unsupported runner architecture" >&2; exit 1 ;;
esac
platform="$(uname -s)_$(uname -m)"
platform="${platform/Linux_aarch64/Linux_arm64}"
registry=europe-west1-docker.pkg.dev
source="$registry/spain-nextgen-staging/basketiq-docker/$service-staging@$digest"
target="$registry/basketiq-app-prod/basketiq-docker/$service"
candidate="$target:validated-${digest#sha256:}"
describe() {
  gcloud artifacts docker images describe "$1" --project basketiq-app-prod --format='value(image_summary.digest)'
}
observed="$(describe "$candidate" 2>/dev/null || true)"
if [ -n "$observed" ]; then
  test "$observed" = "$digest" || exit 1
  exit 0
fi

tmp="$(mktemp -d "${RUNNER_TEMP:?}/biq-release-image.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT
archive="$tmp/gcrane.tar.gz"
curl --fail --silent --show-error --location --max-time 60 \
  "https://github.com/google/go-containerregistry/releases/download/v0.20.6/go-containerregistry_$platform.tar.gz" \
  --output "$archive" || exit 1
printf '%s  %s\n' "$checksum" "$archive" | shasum --algorithm 256 --check || exit 1
tar -xzf "$archive" -C "$tmp" gcrane || exit 1
"$tmp/gcrane" cp "$source" "$candidate" || exit 1
test "$(describe "$candidate")" = "$digest"
