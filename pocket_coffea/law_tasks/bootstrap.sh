#!/usr/bin/env bash
# Sourced by law's job script on an HTCondor worker before RunJobs runs a job
# (pocket_coffea/law_tasks/tasks/jobs.py). law fills in the {{...}} variables at submission.

pocket_coffea_law_bootstrap() {
    export ANALYSIS_STORE="{{analysis_store}}"
    local submit_pythonpath="{{pythonpath}}"
    if [ -n "${submit_pythonpath}" ]; then
        export PYTHONPATH="${submit_pythonpath}${PYTHONPATH:+:${PYTHONPATH}}"
    fi
    # With --transfer-files the workers do not see the store: the code and the jobs' files
    # come as bundles in the job's directory, unpacked here and put on the PYTHONPATH
    local bundles="{{pc_bundles}}"
    if [ -n "${bundles}" ]; then
        local here="${LAW_JOB_INIT_DIR:-${PWD}}"
        local unpacked="${here}/pc_bundles"
        mkdir -p "${unpacked}" || return 1
        local bundle
        for bundle in ${bundles}; do
            tar xzf "${here}/${bundle}" -C "${unpacked}" || return 1
        done
        local pythonpath="${unpacked}"
        local dir
        for dir in {{pc_bundle_dirs}}; do
            pythonpath="${pythonpath}:${unpacked}/${dir}"
        done
        export PYTHONPATH="${pythonpath}${PYTHONPATH:+:${PYTHONPATH}}"
        export POCKET_COFFEA_LAW_JOBS="${unpacked}/jobs"
    fi
    local law_config_file="{{law_config_file}}"
    if [ -n "${law_config_file}" ]; then
        export LAW_CONFIG_FILE="${law_config_file}"
    fi
}

# law's own `law` command puts its site-packages first on sys.path, before PYTHONPATH: in
# an image with PocketCoffea installed, the job would import that PocketCoffea, not the
# submitting session's. law's job script runs `law`, which is then this function
law() {
    python -c "import sys; from law.cli import run; sys.argv[0] = 'law'; sys.exit(run())" "$@"
}
export -f law

pocket_coffea_law_bootstrap
