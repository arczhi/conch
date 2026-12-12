# Toolchain image for the conch evals.
#
# The fixture is polyglot and the agent must run the tests itself inside the sandbox,
# python / go / node / java / rust / gcc / g++ all live here.
#
#   docker build -f evals/Dockerfile -t conch-eval:latest evals
#
# so all seven toolchains live here. The image is big (~1.2G) but builds once.

FROM alpine:3.20

RUN apk add --no-cache \
        bash shadow sudo \
        python3 py3-pip \
        go \
        nodejs npm \
        openjdk17-jdk \
        rust cargo \
        gcc g++ musl-dev make \
        git patch diffutils coreutils procps tzdata

ENV PATH="/usr/lib/jvm/java-17-openjdk/bin:${PATH}" \
    JAVA_HOME="/usr/lib/jvm/java-17-openjdk" \
    GOCACHE="/tmp/gocache" \
    CARGO_HOME="/tmp/cargo" \
    npm_config_cache="/tmp/npm"

WORKDIR /work
CMD ["/bin/sh"]