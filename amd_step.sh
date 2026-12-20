# SPDX-License-Identifier: GPL-3.0-or-later
# Source in a runbook subshell or in the AMD experiment driver.
amd_step_result(){
    local rc=$1
    if ((rc==0));then
        printf 'Step %s (%s) PASSED\n' "$amd_step" "$amd_title" >&2
    else
        printf 'Step %s (%s) FAILED (exit %s)\nNext action: %s\n' \
            "$amd_step" "$amd_title" "$rc" "$amd_next" >&2
    fi
}
amd_step_begin(){
    export LC_ALL=C
    amd_step=$1
    case "$1" in
        1) amd_title='preparation'
           amd_next='Check the repository, CPU prerequisites and the error above. Resolve it and repeat step 1.' ;;
        2) amd_title='pilot'
           amd_next='Stop before the main run. Check helper.log, Boost and CPUFreq restoration, then review pilot quality. Use a fresh output directory for a retry.' ;;
        3) amd_title='main measurement'
           amd_next='Keep the data. Check helper.log and compare the before and after CPUFreq snapshots. Resolve any recovery first. If only plotting failed, rerun the offline plot command.' ;;
        recovery) amd_title='restoration check'
           amd_next='Do not start another measurement. Keep the snapshots and ask the administrator to resolve the differences.' ;;
        *) printf 'Invalid step number\n' >&2; return 2 ;;
    esac
    trap 'amd_step_result "$?"' EXIT
}

amd_runbook_step(){
    set -euo pipefail
    export AMD_RUNBOOK_STEP=1
    amd_step_begin "$1"
}
