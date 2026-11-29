set -euo pipefail

case "${TARGET_ENV:-}" in
  staging)
    test "${PROJECT_ID:-}" = spain-nextgen-staging
    [[ "${CALLBACK_SECRET_VERSION:-}" =~ ^[1-9][0-9]*$ ]] || exit 1
    [[ "${EMBED_SECRET_VERSION:-}" =~ ^[1-9][0-9]*$ ]] || exit 1
    printf 'CALLBACK_SECRET_MAPPING=,BIQ_THEME_JOB_RESULT_TOKEN=BIQ_THEME_JOB_RESULT_TOKEN:%s\n' "$CALLBACK_SECRET_VERSION"
    printf 'PINNED_EMBED_VERSION=%s\n' "$EMBED_SECRET_VERSION"
    ;;
  production)
    test "${PROJECT_ID:-}" = basketiq-app-prod
    [[ "${CALLBACK_SECRET_VERSION:-}" =~ ^[1-9][0-9]*$ ]] || exit 1
    [[ "${EMBED_SECRET_VERSION:-}" =~ ^[1-9][0-9]*$ ]] || exit 1
    [[ "${ONBOARD_S2S_VERSION:-}" =~ ^[1-9][0-9]*$ ]] || exit 1
    printf 'CALLBACK_SECRET_MAPPING=,BIQ_THEME_JOB_RESULT_TOKEN=BIQ_THEME_JOB_RESULT_TOKEN:%s,BIQ_ONBOARD_S2S_SECRET=BIQ_ONBOARD_S2S_SECRET:%s\n' "$CALLBACK_SECRET_VERSION" "$ONBOARD_S2S_VERSION"
    printf 'PINNED_EMBED_VERSION=%s\n' "$EMBED_SECRET_VERSION"
    ;;
  *) exit 1 ;;
esac
