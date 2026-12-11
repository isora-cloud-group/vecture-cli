#!/usr/bin/env bash
# Vecture CLI Installer for Linux/macOS with versioned backups and rollback.
# Usage:
#   ./install.sh                  Install from local repo or remote Git URL
#   ./install.sh --rollback [VER] Roll back to the previous (or specified) version
#   ./install.sh --list-backups   List available version backups
#   ./install.sh --force          Reinstall even if the same version is active

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VECTURE_HOME="${VECTURE_HOME:-$HOME/.local/share/vecture/cli}"
BIN_DIR="${VECTURE_BIN_DIR:-$HOME/.local/bin}"
CATALOG_DB="${VECTURE_CATALOG_DB:-$HOME/.local/share/vecture/catalog.db}"
RELEASES_DIR="$VECTURE_HOME/releases"
BACKUPS_DIR="$VECTURE_HOME/backups"
CURRENT_LINK="$VECTURE_HOME/current"
ACTIVE_VER_FILE="$VECTURE_HOME/active_version"
PREV_VER_FILE="$VECTURE_HOME/previous_version"

ACTION="install"
ROLLBACK_TARGET=""
FORCE_INSTALL=0
SOURCE_PATH="$SCRIPT_DIR"

usage() {
  cat <<'EOF'
Vecture CLI Installer (with automatic upgrade backup & rollback)

Options:
  --source PATH       Path or Git URL of vecture-cli (default: script directory)
  --rollback [VER]    Roll back to the previous version or a specific backed-up version
  --list-backups      List backed-up versions available for rollback
  --force             Reinstall even if the target version is already active
  -h, --help          Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --source)
      SOURCE_PATH="${2:?--source requires a path or URL}"
      shift 2
      ;;
    --rollback)
      ACTION="rollback"
      if [[ $# -gt 1 && "${2}" != --* ]]; then
        ROLLBACK_TARGET="$2"
        shift 2
      else
        shift 1
      fi
      ;;
    --list-backups)
      ACTION="list"
      shift 1
      ;;
    --force)
      FORCE_INSTALL=1
      shift 1
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

find_python() {
  for cand in python3 python; do
    if command -v "$cand" >/dev/null 2>&1; then
      if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
        echo "$cand"
        return 0
      fi
    fi
  done
  echo "ERROR: Python 3.11+ is required." >&2
  exit 1
}

read_source_version() {
  local py="$1"
  local pyproject="$SOURCE_PATH/pyproject.toml"
  if [[ ! -f "$pyproject" ]]; then
    echo "ERROR: pyproject.toml not found at '$SOURCE_PATH'." >&2
    exit 1
  fi
  "$py" -c '
import tomllib, sys
with open(sys.argv[1], "rb") as f:
    data = tomllib.load(f)
print(data["project"]["version"])
' "$pyproject"
}

major_of() {
  echo "${1%%.*}"
}

write_wrapper() {
  mkdir -p "$BIN_DIR"
  cat > "$BIN_DIR/vecture" <<EOF
#!/usr/bin/env bash
set -euo pipefail
exec "$CURRENT_LINK/venv/bin/vecture" "\$@"
EOF
  chmod 0755 "$BIN_DIR/vecture"
}

backup_previous_version() {
  local prev_ver="$1"
  local new_ver="$2"
  local prev_release="$RELEASES_DIR/$prev_ver"
  local backup_dir="$BACKUPS_DIR/$prev_ver"

  if [[ ! -d "$prev_release" ]]; then
    return 0
  fi

  mkdir -p "$backup_dir"
  rm -rf "$backup_dir/release"
  cp -a "$prev_release" "$backup_dir/release"

  if [[ -f "$CATALOG_DB" ]]; then
    cp -p "$CATALOG_DB" "$backup_dir/catalog.db.bak"
    chmod 0600 "$backup_dir/catalog.db.bak" || true
  fi

  cat > "$backup_dir/metadata.json" <<EOF
{
  "backed_up_version": "$prev_ver",
  "replaced_by_version": "$new_ver",
  "timestamp_utc": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}
EOF
  chmod 0600 "$backup_dir/metadata.json" || true

  local prev_major new_major
  prev_major="$(major_of "$prev_ver")"
  new_major="$(major_of "$new_ver")"
  if [[ "$new_major" != "$prev_major" ]]; then
    echo "[BACKUP] Major version upgrade ($prev_ver -> $new_ver): saved backup to $backup_dir"
  else
    echo "[BACKUP] Upgrade ($prev_ver -> $new_ver): saved backup to $backup_dir"
  fi
}

list_backups() {
  echo "Vecture CLI Home: $VECTURE_HOME"
  if [[ -f "$ACTIVE_VER_FILE" ]]; then
    echo "Active version:   $(cat "$ACTIVE_VER_FILE")"
  else
    echo "Active version:   (none)"
  fi
  echo "Available backups:"
  if [[ ! -d "$BACKUPS_DIR" ]] || [[ -z "$(ls -A "$BACKUPS_DIR" 2>/dev/null || true)" ]]; then
    echo "  (none)"
    return 0
  fi
  for dir in "$BACKUPS_DIR"/*; do
    [[ -d "$dir" ]] || continue
    local ver
    ver="$(basename "$dir")"
    echo "  - $ver ($dir)"
  done
}

do_rollback() {
  local target="$ROLLBACK_TARGET"
  if [[ -z "$target" ]]; then
    if [[ -f "$PREV_VER_FILE" ]]; then
      target="$(cat "$PREV_VER_FILE")"
    else
      echo "ERROR: No previous_version recorded. Specify a version explicitly with --rollback <version>." >&2
      list_backups
      exit 1
    fi
  fi

  local backup_dir="$BACKUPS_DIR/$target"
  if [[ ! -d "$backup_dir/release" ]]; then
    echo "ERROR: Backup for version '$target' was not found in $BACKUPS_DIR." >&2
    list_backups
    exit 1
  fi

  local current_ver=""
  if [[ -f "$ACTIVE_VER_FILE" ]]; then
    current_ver="$(cat "$ACTIVE_VER_FILE")"
  fi

  mkdir -p "$RELEASES_DIR"
  rm -rf "$RELEASES_DIR/$target"
  cp -a "$backup_dir/release" "$RELEASES_DIR/$target"
  ln -sfn "$RELEASES_DIR/$target" "$CURRENT_LINK"
  write_wrapper

  if [[ -f "$backup_dir/catalog.db.bak" ]]; then
    mkdir -p "$(dirname "$CATALOG_DB")"
    if [[ -f "$CATALOG_DB" ]]; then
      cp -p "$CATALOG_DB" "$CATALOG_DB.pre-rollback.$(date -u +%Y%m%d%H%M%S).bak"
    fi
    cp -p "$backup_dir/catalog.db.bak" "$CATALOG_DB"
    chmod 0600 "$CATALOG_DB" || true
  fi

  if [[ -n "$current_ver" && "$current_ver" != "$target" ]]; then
    echo "$current_ver" > "$PREV_VER_FILE"
  fi
  echo "$target" > "$ACTIVE_VER_FILE"

  echo "[ROLLBACK] Restored vecture-cli $target successfully."
  "$BIN_DIR/vecture" --version
}

do_install() {
  local py
  py="$(find_python)"
  local target_ver
  target_ver="$(read_source_version "$py")"

  mkdir -p "$RELEASES_DIR" "$BACKUPS_DIR"

  local active_ver=""
  if [[ -f "$ACTIVE_VER_FILE" ]]; then
    active_ver="$(cat "$ACTIVE_VER_FILE")"
  fi

  if [[ "$active_ver" == "$target_ver" && "$FORCE_INSTALL" -eq 0 ]]; then
    echo "vecture-cli $target_ver is already active. Use --force to reinstall."
    exit 0
  fi

  if [[ -n "$active_ver" && "$active_ver" != "$target_ver" ]]; then
    backup_previous_version "$active_ver" "$target_ver"
    echo "$active_ver" > "$PREV_VER_FILE"
  fi

  local release_dir="$RELEASES_DIR/$target_ver"
  rm -rf "$release_dir"
  mkdir -p "$release_dir"

  echo "[INSTALL] Creating isolated venv for vecture-cli $target_ver..."
  "$py" -m venv "$release_dir/venv"
  "$release_dir/venv/bin/pip" install --upgrade pip >/dev/null
  "$release_dir/venv/bin/pip" install "$SOURCE_PATH"

  ln -sfn "$release_dir" "$CURRENT_LINK"
  write_wrapper
  echo "$target_ver" > "$ACTIVE_VER_FILE"

  echo "[OK] Installed vecture-cli $target_ver -> $BIN_DIR/vecture"
  "$BIN_DIR/vecture" --version
  if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
    echo "NOTE: Add $BIN_DIR to your PATH (e.g. export PATH=\"$BIN_DIR:\$PATH\")."
  fi
}

case "$ACTION" in
  install) do_install ;;
  rollback) do_rollback ;;
  list) list_backups ;;
esac
