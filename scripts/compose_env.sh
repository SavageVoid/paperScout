# shellcheck shell=bash
# Sourced, not run: export the stack's compose settings from compose.env at the
# repo root, keeping any value the caller already exported (an explicit override
# wins). Callers must cd to the repo root first.
if [ ! -f compose.env ]; then
    echo "compose_env.sh: compose.env not found in $(pwd)" >&2
    return 2
fi
while IFS='=' read -r _key _value; do
    case "$_key" in ''|\#*) continue ;; esac
    if [ -z "${!_key:-}" ]; then export "$_key=$_value"; fi
done < compose.env
unset _key _value
