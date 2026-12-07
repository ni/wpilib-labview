# Build environment for the add-on archives (see scripts/build-in-docker.sh).
# strip for both x86-64 and aarch64 removes debug info from the Linux libraries.
# Pinned by digest; Dependabot updates it.
FROM ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        binutils \
        binutils-aarch64-linux-gnu \
        ca-certificates \
        git \
        python3 \
    && rm -rf /var/lib/apt/lists/*
