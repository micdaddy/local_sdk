#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_DIR="$HOME/.local_sdk"

mkdir -p "$TARGET_DIR"
cp "$SCRIPT_DIR/ai_tools.py" "$TARGET_DIR/ai_tools.py"
cp "$SCRIPT_DIR/ai_shell.sh" "$TARGET_DIR/ai_shell.sh"
chmod +x "$TARGET_DIR/ai_tools.py" "$TARGET_DIR/ai_shell.sh"

# Detect shell profile (~/.zshrc on macOS/Zsh, ~/.bashrc on Linux/Bash)
if [ -n "$ZSH_VERSION" ] || [ "$(uname -s)" = "Darwin" ]; then
    RC_FILE="$HOME/.zshrc"
else
    RC_FILE="$HOME/.bashrc"
fi

touch "$RC_FILE"
SOURCE_LINE='[ -f "$HOME/.local_sdk/ai_shell.sh" ] && source "$HOME/.local_sdk/ai_shell.sh"'

if ! grep -Fq ".local_sdk/ai_shell.sh" "$RC_FILE"; then
    printf "\n# Cross-platform Local AI SDK tools\n%s\n" "$SOURCE_LINE" >> "$RC_FILE"
    echo "Added source line to $RC_FILE"
else
    echo "Already configured in $RC_FILE"
fi

echo "Installed to $TARGET_DIR. Run 'source $RC_FILE' or open a new terminal, then type 'mycmds'."
