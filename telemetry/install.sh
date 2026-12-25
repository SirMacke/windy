#!/bin/bash

# Stop at the first step that fails, and say so
set -Eeuo pipefail
trap 'echo "Installation failed: \"$BASH_COMMAND\" (install.sh line $LINENO)" >&2' ERR

# Default options
SYSTEM_WIDE=false
COMPONENT="all"  # all, collector, api

# Process command line arguments
while [[ $# -gt 0 ]]; do
    case $1 in
        --system)
            SYSTEM_WIDE=true
            shift
            ;;
        --user)
            SYSTEM_WIDE=false
            shift
            ;;
        --all)
            COMPONENT="all"
            shift
            ;;
        --collector)
            COMPONENT="collector"
            shift
            ;;
        --api)
            COMPONENT="api"
            shift
            ;;
        *)
            echo "Unknown option: $1"
            echo "Usage: $0 [--system|--user] [--all|--collector|--api]"
            exit 1
            ;;
    esac
done

if [ "$(id -u)" -eq 0 ]; then
    echo "Do not run this as root: the service runs as the user who installs it." >&2
    echo "Run it as that user, without sudo. With --system it calls sudo where needed." >&2
    exit 1
fi

# The services run from this folder, wherever it is
cd "$(dirname "${BASH_SOURCE[0]}")"
PROJECT_DIR=$(pwd)
case $PROJECT_DIR in
    *[\"\'\\\$%\&\|]*)
        echo "Move the project to a folder without \" ' \\ \$ % & or | in its path: $PROJECT_DIR" >&2
        exit 1
        ;;
esac

# Create the virtual environment if it is missing or half-made
if ! .venv/bin/python -m pip --version &> /dev/null; then
    echo "Creating virtual environment..."
    python3 -m venv --clear .venv
fi

echo "Installing dependencies..."
.venv/bin/python -m pip install -r requirements.txt

mkdir -p data

# Copy .env.example to .env if .env doesn't exist
if [ ! -f ".env" ]; then
    echo "Creating .env file from example..."
    cp .env.example .env
fi

# Replace the example API key, which is public, with a random one
if grep -q "your_secret_api_key_here" .env; then
    echo "Generating an API key in .env..."
    API_KEY=$(.venv/bin/python -c "import secrets; print(secrets.token_hex(16))")
    sed -i "s/your_secret_api_key_here/$API_KEY/g" .env
fi

SERVICE="windy-$COMPONENT.service"
if [ "$COMPONENT" = "all" ]; then
    SERVICE="windy-telemetry.service"
fi

# Fill in the service template: project folder, user and boot target
render_service() {
    sed -e "/^# Template/d" -e "s|@PROJECT_DIR@|$PROJECT_DIR|g" "$@" "systemd/$SERVICE"
}

if $SYSTEM_WIDE; then
    echo "Installing $SERVICE system-wide..."
    SYSTEMCTL="sudo systemctl"
    JOURNALCTL="sudo journalctl"
    render_service -e "s|@USER@|$(id -un)|" -e "s|@TARGET@|multi-user.target|" \
        | sudo tee "/etc/systemd/system/$SERVICE" > /dev/null
else
    echo "Installing $SERVICE for current user..."
    SYSTEMCTL="systemctl --user"
    JOURNALCTL="journalctl --user"
    mkdir -p ~/.config/systemd/user
    # A user service always runs as its own user, so it needs no User= line
    render_service -e "/^User=/d" -e "s|@TARGET@|default.target|" > ~/.config/systemd/user/"$SERVICE"
fi

# Turn off services from an earlier install that would do the same work next to this one
turn_off() {  # turn_off <command to ask with> <command to change with> <service>...
    local ask=$1 change=$2 old
    shift 2
    for old in "$@"; do
        if $ask is-enabled --quiet "$old" 2> /dev/null; then
            echo "Turning off $old from an earlier install ($change)..."
            $change disable --now "$old"
        fi
    done
}
SAME_WORK=(windy-telemetry.service)
if [ "$COMPONENT" = "all" ]; then
    SAME_WORK+=(windy-collector.service windy-api.service)
else
    SAME_WORK+=("$SERVICE")
fi
OTHERS=()
for name in "${SAME_WORK[@]}"; do
    [ "$name" = "$SERVICE" ] || OTHERS+=("$name")
done
if $SYSTEM_WIDE; then
    turn_off "systemctl" "sudo systemctl" "${OTHERS[@]}"
    turn_off "systemctl --user" "systemctl --user" "${SAME_WORK[@]}"
else
    turn_off "systemctl --user" "systemctl --user" "${OTHERS[@]}"
    turn_off "systemctl" "sudo systemctl" "${SAME_WORK[@]}"
fi

$SYSTEMCTL daemon-reload
$SYSTEMCTL enable "$SERVICE"
$SYSTEMCTL restart "$SERVICE"

# systemd reports a successful start even if the program stops right after it
echo "Checking that $SERVICE keeps running..."
sleep 10
if ! $SYSTEMCTL is-active --quiet "$SERVICE"; then
    echo "Installation failed: $SERVICE started but is not running. See why with:" >&2
    echo "  $JOURNALCTL -u $SERVICE -n 50" >&2
    exit 1
fi

# Without lingering, user services stop at logout and do not start at boot
if ! $SYSTEM_WIDE && ! loginctl enable-linger "$(id -un)"; then
    echo "Installation failed: $SERVICE runs now, but will stop when you log out and" >&2
    echo "will not start at boot. Run this, then run the installer again:" >&2
    echo "  sudo loginctl enable-linger $(id -un)" >&2
    exit 1
fi

echo "Installation complete! $SERVICE is running and will start at boot."
echo ""
echo "To view service status: $SYSTEMCTL status $SERVICE"
echo "To view logs: $JOURNALCTL -u $SERVICE -f"
