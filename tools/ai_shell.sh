alias ui='python3 -m local_sdk ui'
alias start-router='python3 -m local_sdk ensure-stack'
﻿alias sts='python3 ~/.local_sdk/ai_tools.py sts'
alias status-ai='sts'
alias rst='python3 ~/.local_sdk/ai_tools.py rst'
alias rest-ai='rst'

sdk() {
    local dir
    dir=$(python3 ~/.local_sdk/ai_tools.py sdk)
    [ -d "$dir" ] && cd "$dir" && echo "Ready in $dir"
}

clr() {
    for p in $(pgrep -f "bash|zsh"); do
        [ "$p" != "$$" ] && [ "$p" != "$PPID" ] && kill -9 "$p" 2>/dev/null
    done
    echo "Closed other shell sessions."
}

mycmds() {
    printf "\n--- Cross-Platform AI Commands ---\n"
    printf "  sts    : Check GPU VRAM, System RAM, active processes and port 8080\n"
    printf "  clr    : Close other idle shell sessions\n"
    printf "  rst    : Full reset - stop engines/routers and release VRAM/RAM\n"
    printf "  sdk    : Auto-find and jump into _LOCAL_AI_SDK\n"
    printf "  ui     : Launch the local web dashboard
  mycmds : Show this list\n\n"
}
