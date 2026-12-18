#!/usr/bin/env bash
# Sourced by law's job script on an HTCondor worker before RunJobs runs a job
# (pocket_coffea/law_tasks/tasks/jobs.py). law fills in the {{...}} variables at submission.

pocket_coffea_law_bootstrap() {
    export ANALYSIS_STORE="{{analysis_store}}"
    export PYTHONPATH="{{pythonpath}}${PYTHONPATH:+:${PYTHONPATH}}"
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
