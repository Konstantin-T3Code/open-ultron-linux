#!/usr/bin/env bash
# Scan a clean snapshot, before installing dependencies. Additional private
# patterns and exact exceptions are supplied only by the private exporter.
set -euo pipefail
TARGET=${1:?Usage: scan-public.sh directory}
shift
MARKER=.ultron-public-export
identifiers='[/]home/'
ALLOWLIST=("$@")
die() { echo "error: $*" >&2; exit 1; }

# Exact SHA-256 prefixes of reviewed synthetic test values, one assignment
# from subprocess output, and the icon's embedded WebP. Bind each to its path
# and rule so a different value in the same file still fails the scan.
reviewed() {
  local sum
  sum=$(printf '%s' "$3" | sha256sum)
  case "$1|$2|${sum:0:32}" in
    "brain/tests/test_speech_text.py|phone-national|f209dd9293812db4d04e34935b4227bd") return 0 ;;
    "brain/tests/test_tools.py|password|92484bf271ac5f1a519e615fc7d6aa87") return 0 ;;
    "brain/tests/test_tools.py|long-blob|86cd2d2a95a72152010970f791b1f8e5") return 0 ;;
    "brain/tests/test_guard.py|password|bb56795ad574047611b96b82b64771cf") return 0 ;;
    "brain/tests/test_bitwarden.py|password|65d2749c3cae8f4e3f3480b6c7feaff8") return 0 ;;
    "brain/tests/test_agents.py|password|2956d0766c5f8ed44351c9c973a23e77") return 0 ;;
    "brain/src/ultron/tools_bitwarden.py|password|0ca1228d1bf2ead019adfff37daa75dc") return 0 ;;
    "assets/icon.svg|long-blob|4e42a5b6f45eddf621db1937b7589535") return 0 ;;
    *) return 1 ;;
  esac
}

FINDINGS=0

report() {
  local file=$1 line=$2 name=$3 text=$4
  case "$name" in
    secret|password|long-blob|long-hex) text="[redacted]" ;;
    *) text=${text:0:160} ;;
  esac
  printf '%s:%s: [%s] %s\n' "$file" "$line" "$name" "$text"
  FINDINGS=$((FINDINGS + 1))
}

is_allowed() {
  local key="$1|$2" entry
  for entry in "${ALLOWLIST[@]}"; do
    [[ $entry == "$key" ]] && return 0
  done
  return 1
}

# scan_rule NAME ERE [OK_REGEX]
# Reports every match of ERE in the export (text files only). A match whose
# text matches OK_REGEX, or is on the ALLOWLIST, is not reported.
scan_rule() {
  local name=$1 re=$2 ok=${3:-} hits line file lineno match
  hits=$(cd "$TARGET" || exit 2
    grep -rIinoE \
    --exclude-dir=.git \
    --exclude='*.png' --exclude='*.lock' --exclude='*.qsb' \
    --exclude="$MARKER" \
    -e "$re" .) || [[ $? == 1 ]] || die "grep failed for $name"
  while IFS= read -r line; do
    [[ -n $line ]] || continue
    line=${line#./}
    # Maildir filenames can contain colons.
    [[ $line =~ ^(.+):([0-9]+):(.*)$ ]] || die "cannot parse grep output"
    file=${BASH_REMATCH[1]}
    lineno=${BASH_REMATCH[2]}
    match=${BASH_REMATCH[3]}
    if [[ -n $ok && $match =~ $ok ]]; then
      continue
    fi
    if is_allowed "$file" "$match" || reviewed "$file" "$name" "$match"; then
      continue
    fi
    report "$file" "$lineno" "$name" "$match"
  done <<< "$hits"
}

if [[ -n ${ULTRON_PRIVATE_PATTERN:-} ]]; then
  scan_rule private "$ULTRON_PRIVATE_PATTERN"
  identifiers+="|$ULTRON_PRIVATE_PATTERN"
fi
scan_rule home-path '[/]home/[^[:space:]]*'
scan_rule email '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}' \
  '^(noreply@anthropic\.com|.*@example\.(com|org|net|test)|.*@users\.noreply\.github\.com)$'
scan_rule phone '\+[0-9]{1,3}[ ()./-]?[0-9][0-9 ()./-]{6,}[0-9]'
scan_rule phone-national '\b0[1-9][0-9]{1,4}[ /-][0-9]{5,8}\b'
scan_rule secret '-----[B]EGIN|sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16}|xox[bp]-[A-Za-z0-9-]{10,}'
scan_rule password 'password[[:space:]]*[:=][[:space:]]*[^[:space:]]{4,}'
scan_rule long-blob '[A-Za-z0-9+/]{40,}={0,2}'
scan_rule long-hex '[0-9a-fA-F]{40,}'

# File names and directory names.
paths=$(cd "$TARGET" && find . -mindepth 1 -printf '%P\n') || die "cannot enumerate export"
name_hits=$(grep -iE "$identifiers" <<< "$paths") || [[ $? == 1 ]] || die "filename scan failed"
while IFS= read -r name; do
  [[ -n $name ]] || continue
  report "$name" 0 path-name "$name"
done <<< "$name_hits"

if ((FINDINGS > 0)); then
  echo "scan: $FINDINGS finding(s). Review the list before publishing."
  exit 2
fi
echo "scan: clean"
