#!/bin/sh
# Copyright 2026 ntwest
# POSIX sh: macOS /bin/sh, dash, and ash run this without Bash.
set -eu
unset CDPATH

tool_name="agent-practice-quota-select"
notice="CLI-only, no host plugin"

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
	token=$1
	if [ -z "$token" ]; then
		die_usage "empty host in --host list"
	fi
	if [ -n "$host_list" ]; then
		host_list="${host_list}
${token}"
	else
		host_list=$token
	fi
}

add_host_csv() {
	value=$1
	rest=$value
	if [ -z "$value" ]; then
		die_usage "missing value for --host"
	fi
	while :; do
		case $rest in
		*,*)
			part=${rest%%,*}
			rest=${rest#*,}
			append_host "$part"
			;;
		*)
			append_host "$rest"
			break
			;;
		esac
	done
}

parse_args() {
	while [ "$#" -gt 0 ]; do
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
			if [ "$#" -lt 2 ]; then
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
	saw_auto=0
	saw_all=0
	saw_none=0
	saw_specific=0
	if [ -z "$host_list" ]; then
		host_list=auto
		return 0
	fi
	# Split on newlines without dropping an empty field. IFS whitespace would.
	newline='
'
	rest=$host_list
	while :; do
		case $rest in
		*"$newline"*)
			token=${rest%%"$newline"*}
			rest=${rest#*"$newline"}
			more=1
			;;
		*)
			token=$rest
			more=0
			;;
		esac
		case $token in
		auto) saw_auto=1 ;;
		all) saw_all=1 ;;
		none) saw_none=1 ;;
		claude | codex | grok | agy) saw_specific=1 ;;
		"") die_usage "empty host in --host list" ;;
		*) die_usage "unknown host: ${token}" ;;
		esac
		if [ "$more" -eq 0 ]; then
			break
		fi
	done
	mode_count=$((saw_auto + saw_all + saw_none))
	if [ "$mode_count" -gt 1 ]; then
		die_usage "--host modes auto, all, and none cannot be combined"
	fi
	if [ "$mode_count" -eq 1 ] && [ "$saw_specific" -eq 1 ]; then
		die_usage "--host modes auto, all, and none cannot be combined with a host name"
	fi
}

# Quote one argument the way a POSIX shell would pass it, matching bash %q for safe text.
shell_quote() {
	quote_value=$1
	case $quote_value in
	'' | *[!ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_@%+=:,./-]*) ;;
	*)
		printf '%s' "$quote_value"
		return 0
		;;
	esac
	printf "'"
	while [ -n "$quote_value" ]; do
		case $quote_value in
		\'*)
			printf "'\\''"
			quote_value=${quote_value#?}
			;;
		*)
			quote_head=${quote_value%%\'*}
			printf '%s' "$quote_head"
			quote_value=${quote_value#"$quote_head"}
			;;
		esac
	done
	printf "'"
}

print_command() {
	printed=0
	for part in "$@"; do
		if [ "$printed" -eq 1 ]; then
			printf ' '
		fi
		shell_quote "$part"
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
	script_path=$0
	case $script_path in
	/*) ;;
	*) script_path=$(pwd)/$script_path || exit 1 ;;
	esac
	script_dir=${script_path%/*}
	if [ "$script_dir" = "$script_path" ]; then
		script_dir=.
	fi
	cd -- "$script_dir" || exit 1
	pwd
}

install_tool() {
	root=$(checkout_root) || exit 1
	if [ "$dry_run" -eq 1 ]; then
		if [ "$editable" -eq 1 ]; then
			print_command uv tool install --reinstall --editable "$root"
		else
			print_command uv tool install --reinstall "$root"
		fi
		return 0
	fi
	require_uv
	if [ "$editable" -eq 1 ]; then
		UV_LINK_MODE=copy uv tool install --reinstall --editable "$root" || exit 1
	else
		UV_LINK_MODE=copy uv tool install --reinstall "$root" || exit 1
	fi
}

uninstall_tool() {
	status=0
	if [ "$dry_run" -eq 1 ]; then
		print_command uv tool uninstall "$tool_name"
		return 0
	fi
	require_uv
	# Send stdout through, and keep stderr for the not-installed check.
	{
		err=$(
			{
				uv tool uninstall "$tool_name"
			} 2>&1 1>&3
		) || status=$?
	} 3>&1
	if [ -n "$err" ]; then
		printf '%s\n' "$err" >&2
	fi
	if [ "$status" -eq 0 ]; then
		return 0
	fi
	not_installed="error: \`${tool_name}\` is not installed"
	if [ "$err" = "$not_installed" ]; then
		printf '%s is not installed\n' "$tool_name"
		return 0
	fi
	exit 1
}

main() {
	parse_args "$@"
	if [ "$editable" -eq 1 ] && [ "$do_uninstall" -eq 1 ]; then
		die_usage "--editable cannot be combined with --uninstall"
	fi
	validate_hosts
	if [ "$dry_run" -eq 0 ]; then
		require_uv
	fi
	if [ "$positional_host" -eq 1 ]; then
		printf '%s\n' "positional host argument is deprecated; use --host" >&2
	fi
	printf '%s\n' "$notice"
	if [ "$do_uninstall" -eq 1 ]; then
		uninstall_tool
	else
		install_tool
	fi
}

main "$@"
