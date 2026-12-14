#!/usr/bin/env bash

# Extensions data fetch, use for Extensions that are synced by some online source

COCKPIT_RELEASE_URL="https://github.com/bluerobotics/cockpit/releases/latest"
MAJOR_TOM_RELEASE_URL="https://blueos.cloud/major_tom/install"

curl() { command curl --retry 5 --retry-all-errors --retry-max-time 120 --connect-timeout 10 --max-time 60 "$@"; }

# The release page redirects to the latest tag and, unlike the API, is not rate limited
cockpit_release_url=$(curl -fsSLI -o /dev/null -w '%{url_effective}' --retry 6 --retry-all-errors --retry-delay 20 $COCKPIT_RELEASE_URL)
cockpit_tag_name=${cockpit_release_url##*/}

if [[ $cockpit_tag_name == v* ]]; then
  echo "Using cockpit tag: $cockpit_tag_name"
else
  echo "Could not find the latest release tag of Cockpit." >&2
  exit 1
fi

major_tom_install_data=$(curl -fsSL --connect-timeout 60 --max-time 60 --retry 5 --retry-delay 20 $MAJOR_TOM_RELEASE_URL)

if [[ $major_tom_install_data =~  \"docker\":\ *\"([^\"]+)\" ]]; then
  major_tom_docker="${BASH_REMATCH[1]}"
else
  echo "Could not find the latest release docker value of Major Tom."
  exit 1
fi

if [[ $major_tom_install_data =~  \"tag\":\ *\"([^\"]+)\" ]]; then
  major_tom_tag="${BASH_REMATCH[1]}"
else
  echo "Could not find the latest release tag value of Major Tom."
  exit 1
fi

echo "Using major tom: $major_tom_docker:$major_tom_tag"

# Images pulling

BLUEROBOTICS_COCKPIT_EXT="bluerobotics/cockpit:$cockpit_tag_name"
BLUEROBOTICS_MAJOR_TOM_EXT="$major_tom_docker:$major_tom_tag"

docker pull $BLUEROBOTICS_COCKPIT_EXT
echo "Skipping Major Tom image pull (${BLUEROBOTICS_MAJOR_TOM_EXT})"

# Settings creation

SETTINGS_BASE_DIR="/root/.config/blueos/kraken"

mkdir -p "${SETTINGS_BASE_DIR}"

# Check if the directory creation was successful
if [[ ! -d "${SETTINGS_BASE_DIR}" ]]; then
  echo "Failed to create directory ${SETTINGS_BASE_DIR}"
  exit 1
fi

# Creates kraken V2 settings with default extensions

cat > "${SETTINGS_BASE_DIR}/settings-2.json" <<EOF
{
  "VERSION": 2,
  "extensions": [
    {
      "docker": "bluerobotics/cockpit",
      "enabled": true,
      "identifier": "bluerobotics.cockpit",
      "name": "Cockpit",
      "permissions": "{\"ExposedPorts\":{\"8000/tcp\":{}},\"HostConfig\":{\"PortBindings\":{\"8000/tcp\":[{\"HostPort\":\"\"}]}}}",
      "tag": "$cockpit_tag_name",
      "user_permissions": ""
    }
  ],
  "manifests": []
}
EOF

echo "Default extensions settings configured successfully."
