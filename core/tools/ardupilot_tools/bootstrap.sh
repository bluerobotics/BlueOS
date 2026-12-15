#!/usr/bin/env bash

# Immediately exit on errors
set -e

# Create the logs folder before ardupilot so we prevent a Filebrowser error if the user opens it
# before arming the vehicle for the first time.
if [ -z "$NOSUDO" ]; then
    $SUDO mkdir -p /root/.config/ardupilot-manager/firmware/logs/
fi

# Download firmware defaults
AUTOPILOT_DEFAULT_FIRMWARE_PATH="$HOME/blueos-files/ardupilot-manager/default"
pids=()

download_if_not_exists() {
    local url=$1
    local dest=$2

    if [ ! -f "$dest" ]; then
        echo "Downloading $url to $dest"
        mkdir -p "$(dirname "$dest")"
        # Download to a temporary file, so a failed download never leaves a file at $dest
        wget -q "$url" -O "$dest.tmp" && mv "$dest.tmp" "$dest" && echo "Downloaded $dest" &
        pids+=($!)
    else
        echo "File $dest already exists. Skipping download."
    fi
}

download_if_not_exists "https://firmware.ardupilot.org/Sub/stable-4.5.3/navigator/ardusub" \
                       "$AUTOPILOT_DEFAULT_FIRMWARE_PATH/ardupilot_navigator"

download_if_not_exists "https://firmware.ardupilot.org/Sub/stable-4.5.3/navigator64/ardusub" \
                       "$AUTOPILOT_DEFAULT_FIRMWARE_PATH/ardupilot_navigator64"

download_if_not_exists "https://firmware.ardupilot.org/Sub/stable-4.5.3/Pixhawk1/ardusub.apj" \
                       "$AUTOPILOT_DEFAULT_FIRMWARE_PATH/ardupilot_pixhawk1"

download_if_not_exists "https://firmware.ardupilot.org/Sub/stable-4.5.3/Pixhawk4/ardusub.apj" \
                       "$AUTOPILOT_DEFAULT_FIRMWARE_PATH/ardupilot_pixhawk4"

# Wait for each job, so set -e fails the script if any download failed
for pid in "${pids[@]}"; do
    wait "$pid"
done
echo "All downloads completed."
