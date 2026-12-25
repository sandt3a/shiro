FROM ubuntu:24.04@sha256:33ceb71981b602c1a7443a53469e4dba065f7503eab3078a2d7a57a2ab987517 AS base

ARG APT_MIRROR
RUN set -eu; \
    if [ -n "$APT_MIRROR" ]; then \
        sed -Ei "s@http://(archive|security).ubuntu.com/ubuntu/@${APT_MIRROR%/}/@g" \
            /etc/apt/sources.list.d/ubuntu.sources; \
    fi; \
    apt-get -o Acquire::Retries=3 update; \
    DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=3 install -y --no-install-recommends \
        7zip binutils bsdextrautils build-essential ca-certificates elfutils \
        fd-find file fonts-dejavu-core gcc-multilib gdb gdb-multiarch jq less \
        libfontconfig1 ltrace nasm openjdk-25-jdk-headless patchelf procps \
        python-is-python3 python3 ripgrep strace unzip vim-tiny xxd xz-utils; \
    ln -s /usr/bin/fdfind /usr/local/bin/fd; \
    rm -rf /var/lib/apt/lists/*

FROM base
RUN --mount=type=bind,from=assets,target=/assets \
    --mount=type=bind,source=SHA256SUMS,target=/checksums \
    set -eu; cd /assets; sha256sum -c /checksums; \
    unzip -q ghidra_12.2_PUBLIC_20261016.zip -d /opt; \
    mv /opt/ghidra_12.2_PUBLIC /opt/ghidra; \
    install -d -o 1000 -g 1000 /work /input

COPY ShiroDecompile.java /opt/shiro/
COPY --chmod=755 decompile /usr/local/bin/
ENV PATH="/opt/ghidra/support:${PATH}" HOME=/work LANG=C.UTF-8
USER 1000:1000
WORKDIR /work
CMD ["/bin/bash"]
