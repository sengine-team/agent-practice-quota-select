#!/usr/bin/env bash
# Copyright 2026 ntwest
# shellcheck shell=bash
# Strict options come before any other command. A POSIX shell still reaches the re-exec below.
set -euo pipefail
unset CDPATH
if [ -z "${BASH_VERSION:-}" ]; then
	if command -v bash >/dev/null 2>&1; then
		exec bash "$0" "$@"
	fi
	printf '%s\n' "bash is required to run install.sh" >&2
	exit 1
fi
shopt -s inherit_errexit

readonly tool_name="agent-practice-quota-select"
readonly notice="CLI-only, no host plugin"

editable=0
dry_run=0
do_uninstall=0
positional_host=0
host_list=""

usage() {
	printf '%s\n' \
		'Usage: ./install.sh [--host auto|all|claude|codex|grok|agy|none|<csv>] [--editable] [--dry-run] [--uninstall] [--cli-only] [-h|--help]' \
		'' \
		'Install or remove the agent-practice-quota-select command with uv.' \
		'CLI-only, no host plugin. Any --host value is accepted and does not register a plugin.' \
		'' \
		'  --editable   install this checkout with uv --editable' \
		'  --dry-run    print the uv command without running it' \
		'  --uninstall  remove the uv tool' \
		'  --cli-only   same as --host none' \
		'  --host MODE  auto, all, none, or a comma-separated host list'
}

die_usage() {
	printf '%s\n' "$1" >&2
	printf '%s\n' "Run ./install.sh --help for usage." >&2
	exit 2
}

append_host() {
	local token=$1
	if [[ -z $token ]]; then
		die_usage "empty host in --host list"
	fi
	if [[ -n $host_list ]]; then
		host_list="${host_list}"$'\n'"${token}"
	else
		host_list=$token
	fi
}

add_host_csv() {
	local value=$1
	local rest
	local part
	if [[ -z $value ]]; then
		die_usage "missing value for --host"
	fi
	rest=$value
	while [[ $rest == *,* ]]; do
		part=${rest%%,*}
		rest=${rest#*,}
		append_host "$part"
	done
	append_host "$rest"
}

parse_args() {
	while [[ $# -gt 0 ]]; do
		case $1 in
		-h | --help)
			usage
			exit 0
			;;
		--editable)
			editable=1
			;;
		--dry-run)
			dry_run=1
			;;
		--uninstall)
			do_uninstall=1
			;;
		--cli-only)
			append_host none
			;;
		--host)
			if [[ $# -lt 2 ]]; then
				die_usage "missing value for --host"
			fi
			shift
			add_host_csv "$1"
			;;
		--host=*)
			add_host_csv "${1#--host=}"
			;;
		--) ;;
		claude | codex | grok | agy)
			positional_host=1
			append_host "$1"
			;;
		-*)
			die_usage "unknown option: $1"
			;;
		*)
			die_usage "unknown argument: $1"
			;;
		esac
		shift
	done
}

validate_hosts() {
	local token
	local saw_auto=0
	local saw_all=0
	local saw_none=0
	local saw_specific=0
	local mode_count
	if [[ -z $host_list ]]; then
		host_list="auto"
		return 0
	fi
	while IFS= read -r token; do
		case $token in
		auto) saw_auto=1 ;;
		all) saw_all=1 ;;
		none) saw_none=1 ;;
		claude | codex | grok | agy) saw_specific=1 ;;
		*) die_usage "unknown host: ${token}" ;;
		esac
	done <<<"$host_list"
	mode_count=$((saw_auto + saw_all + saw_none))
	if [[ $mode_count -gt 1 ]]; then
		die_usage "--host modes auto, all, and none cannot be combined"
	fi
	if [[ $mode_count -eq 1 && $saw_specific -eq 1 ]]; then
		die_usage "--host modes auto, all, and none cannot be combined with a host name"
	fi
}

print_command() {
	local part
	local printed=0
	for part in "$@"; do
		if [[ $printed -eq 1 ]]; then
			printf ' '
		fi
		printf '%q' "$part"
		printed=1
	done
	printf '\n'
}

require_uv() {
	if ! command -v uv >/dev/null 2>&1; then
		printf 'uv is required to install %s\n' "$tool_name" >&2
		exit 1
	fi
}

checkout_root() {
	local script_path
	local script_dir
	local root
	script_path=${BASH_SOURCE[0]}
	script_dir=${script_path%/*}
	if [[ $script_dir == "$script_path" ]]; then
		script_dir=.
	fi
	root=$(cd -- "$script_dir" && pwd)
	printf '%s\n' "$root"
}

tool_is_installed() {
	local listing
	local list_status
	local line
	listing=$(uv tool list)
	list_status=$?
	if [[ $list_status -ne 0 ]]; then
		return "$list_status"
	fi
	while IFS= read -r line; do
		if [[ $line == "$tool_name" || $line == "$tool_name "* ]]; then
			return 0
		fi
	done <<<"$listing"
	return 1
}

install_tool() {
	local root
	local -a cmd=()
	root=$(checkout_root)
	cmd=(uv tool install --reinstall)
	if [[ $editable -eq 1 ]]; then
		cmd+=(--editable)
	fi
	cmd+=("$root")
	if [[ $dry_run -eq 1 ]]; then
		print_command "${cmd[@]}"
		return 0
	fi
	require_uv
	if ! "${cmd[@]}"; then
		exit 1
	fi
}

uninstall_tool() {
	local status
	local -a cmd=()
	cmd=(uv tool uninstall "$tool_name")
	if [[ $dry_run -eq 1 ]]; then
		print_command "${cmd[@]}"
		return 0
	fi
	require_uv
	if tool_is_installed; then
		if ! "${cmd[@]}"; then
			exit 1
		fi
		return 0
	else
		status=$?
		if [[ $status -eq 1 ]]; then
			printf '%s is not installed\n' "$tool_name"
			return 0
		fi
		exit 1
	fi
}

main() {
	parse_args "$@"
	if [[ $editable -eq 1 && $do_uninstall -eq 1 ]]; then
		die_usage "--editable cannot be combined with --uninstall"
	fi
	validate_hosts
	if [[ $dry_run -eq 0 ]]; then
		require_uv
	fi
	if [[ $positional_host -eq 1 ]]; then
		printf '%s\n' "positional host argument is deprecated; use --host" >&2
	fi
	printf '%s\n' "$notice"
	if [[ $do_uninstall -eq 1 ]]; then
		uninstall_tool
	else
		install_tool
	fi
}

main "$@"
