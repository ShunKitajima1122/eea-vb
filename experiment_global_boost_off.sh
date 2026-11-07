#!/usr/bin/env bash
# Never silently expand the old core-only protocol to all policies.
echo 'The v5 protocol is retired. See OPERATIONS-ja.md.' >&2
echo 'New ALL-policy experiment: bash experiment_background_low.sh --check NEW_DIRECTORY' >&2
exit 2
