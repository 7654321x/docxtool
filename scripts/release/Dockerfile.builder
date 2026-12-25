# Debian bullseye is a compatibility-build environment, NOT a UnionTech/Kylin OS image.
ARG PYTHON_IMAGE=python:3.10-slim-bullseye
FROM ${PYTHON_IMAGE}
ARG TARGET_OS=linux
ARG TARGET_ARCH=x86_64
LABEL org.opencontainers.image.title="WPS一键排版工具 ${TARGET_OS} ${TARGET_ARCH} candidate builder" \
      org.opencontainers.image.description="Generic Debian/glibc compatibility builder. Real UOS/Kylin WPS testing required."
ENV DEBIAN_FRONTEND=noninteractive PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    binutils file squashfs-tools && \
    rm -rf /var/lib/apt/lists/* && \
    groupadd -g 10001 docxbuilder && useradd -m -u 10001 -g 10001 -s /bin/bash docxbuilder
USER 10001:10001
WORKDIR /work
CMD ["python", "-c", "import platform,sys; print('WPS一键排版工具 compatible builder', platform.machine(), sys.version.split()[0])"]
