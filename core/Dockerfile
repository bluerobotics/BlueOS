# syntax=docker/dockerfile:1.20@sha256:26147acbda4f14c5add9946e2fd2ed543fc402884fd75146bd342a7f6271dc1d
# Override with --build-arg BASE_IMAGE=blueos-base:dev for local builds
ARG BASE_IMAGE=bluerobotics/blueos-base:0.2.8

# Build frontend
FROM --platform=$BUILDPLATFORM oven/bun:1.3.14-slim AS frontend-builder

COPY frontend /home/pi/frontend
ENV BUN_FEATURE_FLAG_DISABLE_STREAMING_INSTALL=1
RUN <<-EOF
set -e

    bun install --frozen-lockfile --cwd /home/pi/frontend
    NODE_OPTIONS=--max-old-space-size=8192 bun run --cwd /home/pi/frontend build

EOF

FROM ${BASE_IMAGE} AS base

# Download binaries
FROM base AS download-binaries
COPY tools /home/pi/tools
RUN apt update && apt install -y --no-install-recommends binutils
RUN /home/pi/tools/install-static-binaries.sh

# Generation of python virtual environment for our libraries and services
FROM base AS install-services-and-libs

RUN apt update && apt install -y --no-install-recommends g++

# UV installation. Pinned: uv writes its version into the virtualenv (pyvenv.cfg), so a new release changes that layer.
ADD --checksum=sha256:51781aafe6950cc659f79873e1bdca55fbb9da6e0ef650bf98093a0f0aaaf453 \
    https://astral.sh/uv/0.13.10/install.sh /uv-installer.sh
RUN sh /uv-installer.sh && rm /uv-installer.sh
ENV PATH="/root/.local/bin/:$PATH"

# Project files. Services are virtual projects (package = false) and run from
# /home/pi/services in the final image, so only their metadata is required to
# resolve dependencies. Copying the source would rebuild this environment on
# every service edit, and the vehicle would re-download the whole virtualenv.
COPY ./uv.lock /home/pi/uv.lock
COPY ./pyproject.toml /home/pi/pyproject.toml
COPY ./.python-version /home/pi/.python-version

COPY --parents libs/*/pyproject.toml /home/pi/
COPY --parents services/*/pyproject.toml /home/pi/

# psutil has no arm/v7 wheel, so uv compiles it in a random directory and the debug info records that path.
# Without debug info the library has the same bytes in every build.
ENV CFLAGS=-g0

# Virtual environment creation and packages installation
WORKDIR /home/pi
RUN uv venv && uv sync --frozen --no-default-groups --no-install-workspace \
    && SITE_PACKAGES=$(.venv/bin/python -c 'import sysconfig; print(sysconfig.get_path("purelib"))') \
    && for lib in libs/*/; do \
        name=$(basename "$lib"); \
        printf '%s\n' "/home/pi/libs/$name/src" > "$SITE_PACKAGES/$name.pth"; \
    done

# Post install scripts. Kept after the sync so a tool-script edit does not
# redo the dependency install above.
COPY --parents tools/ardupilot_tools tools/install-python-libs.sh /home/pi/
RUN BLUEOS_PYTHON_ENVS="/home/pi/.venv" /home/pi/tools/install-python-libs.sh

# Reset default workdir
WORKDIR /home/pi
ENV VIRTUAL_ENV=/home/pi/.venv

# BlueOS base image.
# Layers are ordered by how often their inputs change, least often first. A vehicle pulling an update
# with the classic image store re-downloads the first layer that changed and every layer after it, so a
# layer that changes often must not sit above one that rarely does. The binary order below has the git log
# recipe to re-rank it; do not copy figures from it here, they drift. Services and the frontend change most.
# GIT_DESCRIBE_TAGS changes on every release, so it goes last.
FROM base

# Define arguments for target platform
# These arguments are defined automatically by buildx when using `--platform`
ARG TARGETARCH
ARG TARGETVARIANT

# Set these arguments as environment variables
ENV TARGETARCH=${TARGETARCH}
ENV TARGETVARIANT=${TARGETVARIANT}

# Only the tools that install-system-tools.sh runs, so a change to any other tool does not redo it.
# Keep this list in sync with TOOLS in tools/install-system-tools.sh and the --exclude list below.
# filebrowser: only bootstrap.sh. start.sh runs when the service starts, so it must not change this layer.
COPY --parents \
    tools/ardupilot_tools \
    tools/filebrowser/bootstrap.sh \
    tools/logviewer \
    tools/scripts \
    tools/swagger_ui \
    tools/wifi \
    tools/install-system-tools.sh \
    /home/pi/
RUN /home/pi/tools/install-system-tools.sh

# One layer per binary. Keep this order, do not sort it alphabetically: it follows how often the corresponding
# tools/ directory changes (git log, least often first). A release usually changes only a few, and a pull
# re-downloads from the first changed one. To check or update the order, rank the directories by commits since
# 2025-06 (the binary names differ from the directory names for recorder, mcap-extractor and machineid):
#   for d in tools/*/; do echo "$(git log --since=2025-06-01 --oneline -- $d | wc -l) $d"; done | sort -n
COPY --from=download-binaries /usr/bin/ttyd /usr/bin/
COPY --from=download-binaries /usr/bin/bridges /usr/bin/
COPY --from=download-binaries /usr/bin/disktest /usr/bin/
COPY --from=download-binaries /usr/bin/machineid-cli /usr/bin/
COPY --from=download-binaries /usr/bin/mcap /usr/bin/
COPY --from=download-binaries /usr/bin/zenoh /usr/bin/
COPY --from=download-binaries /usr/bin/blueos-recorder /usr/bin/
COPY --from=download-binaries /usr/bin/mcap-foxglove-video-extract /usr/bin/
COPY --from=download-binaries /usr/bin/mavlink2rest /usr/bin/
COPY --from=download-binaries /usr/bin/linux2rest /usr/bin/
COPY --from=download-binaries /usr/bin/mavlink-server /usr/bin/
COPY --from=download-binaries /usr/bin/mavlink-camera-manager /usr/bin/
COPY --from=download-binaries /usr/bin/blueos_startup_update.py /usr/bin/

COPY --from=install-services-and-libs /home/pi/.venv /usr/blueos/venv

# useradd writes the build day into /etc/shadow. With this set, it writes the fixed epoch, so the layer has the same
# digest in every build. Unset in a local build: useradd then uses the current day.
ARG SOURCE_DATE_EPOCH

RUN <<-EOF
set -e

    # Asserts
    ## When running, the .config folder in the docker is not accessible,
    ## since it gets shadowed by the host's `.config` folder.
    ## If the folder tree contains any files during the build step, it means we put it here by mistake.
    [ -z "$(find '/root/.config' -mindepth 1 -type f)" ]

    # Update blueosrc with the necessary environment variables.
    # GIT_DESCRIBE_TAGS is appended in the last layer; it changes every release.
    RCFILE_PATH="/etc/blueosrc"
    echo "export HISTFILE=/etc/blueos/.bash_history" >> $RCFILE_PATH
    # The terminal shell lives in tmux and never exits cleanly, so write history on every command
    echo "shopt -s histappend" >> $RCFILE_PATH
    echo "export PROMPT_COMMAND='history -a'" >> $RCFILE_PATH
    # start-blueos-core types run-service into the tmux shells on every boot
    echo "export HISTIGNORE='run-service *'" >> $RCFILE_PATH
    echo "export BLUEOS_VENV=/usr/blueos/venv" >> $RCFILE_PATH
    echo "export PATH=/usr/blueos/venv/bin:/usr/blueos/bin:$PATH" >> $RCFILE_PATH
    echo "export RUST_BACKTRACE=1" >> $RCFILE_PATH

    # Setup shortcuts
    mkdir -p /shortcuts
    ln -s /root/.config /shortcuts/configs
    ln -s /var/logs/blueos /shortcuts/system_logs
    ln -s /usr/blueos/userdata /shortcuts/userdata
    ln -s /usr/blueos/extensions /shortcuts/extensions
    ln -s /root/.config/ardupilot-manager /shortcuts/ardupilot_logs
    ln -s / /shortcuts/system_root

    # Setup user
    useradd -m -u 1000 -G dialout blueos

    # Remove /etc/dhcpcd.conf if it exists inside the docker
    # This is to prevent an awkward behavior where docker doesnt find the file
    # on the host system and creates a folder instead, but tries to mount the folder
    # on top of the existing file inside the docker.
    # This allows docker to actually create a folder, which we handle in networksetup.py
    rm -f /etc/dhcpcd.conf

EOF

COPY configuration/tmux.conf /etc/tmux.conf
COPY configuration/motd /etc/motd
COPY start-blueos-core /usr/bin/start-blueos-core
COPY run-service.sh /usr/bin/run-service
COPY ./.vscode /home/pi/.vscode

# Keep the --exclude list in sync with the tools copied above.
# The remaining tools: binary installers (only needed by the download-binaries stage), nginx and the rest.
COPY --exclude=ardupilot_tools --exclude=filebrowser/bootstrap.sh --exclude=logviewer --exclude=scripts \
    --exclude=swagger_ui --exclude=wifi --exclude=install-system-tools.sh tools /home/pi/tools

# An --exclude entry without a matching path in the early COPY would drop that tool from the image silently.
RUN --mount=type=bind,source=tools,target=/context-tools \
    for tool in /context-tools/*; do \
        [ -e "/home/pi/tools/$(basename "$tool")" ] || { echo "$tool is in neither tools COPY"; exit 1; }; \
    done

# Libs and services code
COPY libs /home/pi/libs
COPY services /home/pi/services

# The .pth files written in the install-services-and-libs stage point at libs/<name>/src.
# Fail the build if a lib uses another layout.
RUN for lib in /home/pi/libs/*/; do \
        [ -d "${lib}src" ] || { echo "${lib} has no src directory"; exit 1; }; \
    done

# Frontend changes most often. The git description is not in this bundle; the
# last layer writes it beside these files.
COPY --from=frontend-builder /home/pi/frontend/dist /home/pi/frontend

# Version stamp. Last, because this value changes on every release and a step
# that consumes it invalidates every layer above it.
ARG GIT_DESCRIBE_TAGS
ARG GIT_COMMIT_DATE
# The frontend never treats the fallback as a tag build; the distance 999 marks a local build without the argument.
ENV GIT_DESCRIBE_TAGS=${GIT_DESCRIBE_TAGS:-0.0.0-999-g00000000}
RUN <<-EOF
set -e

    # The format can be invalid if someone builds BlueOS without a tag as reference.
    if ! echo "$GIT_DESCRIBE_TAGS" | grep -Eq -- '-[0-9]+-g[a-f0-9]{8,}$'; then
        echo "Invalid format: $GIT_DESCRIBE_TAGS (E.g: <TAG>-<COMMIT_NUMBER>-g<SHORT_HASH>)"
        exit 1
    fi

    echo "export GIT_DESCRIBE_TAGS=$GIT_DESCRIBE_TAGS" >> /etc/blueosrc
    printf '%s\n%s\n' "$GIT_DESCRIBE_TAGS" "$GIT_COMMIT_DATE" > /home/pi/frontend/blueos-version

EOF

# Start
CMD ["/bin/bash", "-i", "-c", "/usr/bin/start-blueos-core && sleep infinity"]
