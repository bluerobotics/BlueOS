#!/usr/bin/env bash

declare -a isort_args=()
declare -a black_args=()
: "${fixing:=false}"

# black is not in the core workspace: see the comment on the lint group in core/pyproject.toml.
black() {
    uvx --python "$(cat "$CORE_DIR/.python-version")" --with click==8.4.2 black==22.3.0 "$@"
}

setup_python_environment() {
    local env_label="$1"
    local project_dir="$2"
    echo "Setting up ${env_label} environment"
    uv sync --locked --all-groups --project "$project_dir"
    # shellcheck disable=SC1091
    source "$project_dir/.venv/bin/activate"
    export VIRTUAL_ENV="$project_dir/.venv"
    export PATH="$VIRTUAL_ENV/bin:$PATH"
}

collect_python_files() {
    git -C "$CORE_DIR" ls-files '*.py' |
    while read -r file; do
        [[ -z "$file" ]] && continue
        echo "$file"
    done
}

collect_mypy_targets() {
    git -C "$CORE_DIR" ls-files '*/pyproject.toml' |
    while read -r project; do
        [[ $project == libs/* || $project == services/* ]] || continue
        echo "$(dirname "$project")"
    done
}

run_python_checks() {
    local env_label="$1"
    local pytest_ignores_ref="$2"
    local pytest_targets_ref="$3"
    local -n pytest_ignores="$pytest_ignores_ref"
    local -n pytest_targets="$pytest_targets_ref"

    echo "Running Python tooling for ${env_label}"

    local python_files=()
    mapfile -t python_files < <(collect_python_files)

    if [ "${#python_files[@]}" -eq 0 ]; then
        echo "No Python files found for ${env_label}, skipping."
        return
    fi

    pushd "$CORE_DIR" >/dev/null || return 1

    echo "Running isort (${env_label}).."
    # The 1.4-dev imports are sorted package by package: isort needs each package root as its source path.
    local package
    while read -r package; do
        isort --src-path="$package" "${isort_args[@]}" "$package"
    done < <(collect_mypy_targets)

    echo "Running black (${env_label}).."
    black "${black_args[@]}" "${python_files[@]}"

    if [ "$fixing" = true ]; then
        popd >/dev/null || return 1
        return
    fi

    echo "Running ruff (${env_label}).."
    ruff check "${python_files[@]}"

    echo "Running pylint (${env_label}).."
    pylint "${python_files[@]}"

    local mypy_targets=()
    mapfile -t mypy_targets < <(collect_mypy_targets)
    if [ "${#mypy_targets[@]}" -gt 0 ]; then
        echo "Running mypy (${env_label}).."
        local mypy_bin="${VIRTUAL_ENV:-}/bin/mypy"
        if [ ! -x "$mypy_bin" ]; then
            mypy_bin="$(command -v mypy || true)"
        fi
        if [ -z "$mypy_bin" ]; then
            echo "mypy executable not found in virtualenv or PATH." >&2
            exit 1
        fi
        printf '%s\n' "${mypy_targets[@]}" | parallel "$mypy_bin" --config-file "$CORE_DIR/pyproject.toml" {} --cache-dir {}/__mypycache__
    fi

    echo "Running pytest (${env_label}).."
    # The tests of the bootstrap image open files relative to the repository root, so they run from there.
    # They write their coverage into the file of the core run, which then appends to it.
    (cd "$ROOT_DIR" && COVERAGE_FILE="$CORE_DIR/.coverage" pytest -c "$CORE_DIR/pyproject.toml" --rootdir "$ROOT_DIR" \
        -n 10 --cov="$ROOT_DIR/bootstrap" --cov-config="$CORE_DIR/pyproject.toml" --cov-report= --cov-fail-under=0 bootstrap)
    local pytest_args=(
        -n 10
        --durations=0
        --cov-append
        --cov="$CORE_DIR"
        --cov="$ROOT_DIR/bootstrap"
        --cov-report term
        --cov-report html
    )
    local ignore_path
    for ignore_path in "${pytest_ignores[@]}"; do
        [[ -z "$ignore_path" ]] && continue
        pytest_args+=(--ignore "$ignore_path")
    done
    if [ "${#pytest_targets[@]}" -gt 0 ]; then
        pytest_args+=("${pytest_targets[@]}")
    fi
    pytest "${pytest_args[@]}"

    popd >/dev/null || return 1
}

run_environment_phase() {
    local env_label="$1"
    local project_dir="$2"
    local pytest_ignores_ref="$3"
    local pytest_targets_ref="$4"
    local run_bootstrap="${5:-false}"

    (
        setup_python_environment "$env_label" "$project_dir"
        if [ "$run_bootstrap" = true ]; then
            bootstrap_runtime_dependencies
        fi
        run_python_checks "$env_label" "$pytest_ignores_ref" "$pytest_targets_ref"
    )
}
