FROM --platform=$BUILDPLATFORM alpine:3.23 AS tools
ARG TARGETARCH
WORKDIR /tools
RUN case "$TARGETARCH" in \
      amd64) arch=64bit; sha=9c5108bd1f6466f4d97d59c9ae44248d7b0d8605b7b80e10d34f52eb6cae67c4 ;; \
      arm64) arch=arm64; sha=56f4dde81ae5031fe69db3f41eb612ec48e5cd97ef89cc95e572eb098fb7175b ;; \
      *) exit 1 ;; \
    esac && \
    wget -qO s5cmd.tar.gz "https://github.com/terryrankine/s5cmd/releases/download/v2.4.2/s5cmd_2.4.2_Linux-$arch.tar.gz" && \
    echo "$sha  s5cmd.tar.gz" | sha256sum -c - && \
    tar -xzf s5cmd.tar.gz s5cmd

ADD --checksum=sha256:67a45db99b8ef0260c3fac9a2e3749fd8fa350a15e235dd3c29b356d97755c75 \
    https://github.com/linux-test-project/lcov/releases/download/v2.6/lcov-2.6.tar.gz lcov.tar.gz
RUN tar -xzf lcov.tar.gz lcov-2.6/bin lcov-2.6/lib

FROM python:3.12-alpine3.23
WORKDIR /work
RUN apk add --no-cache git bash perl perl-capture-tiny perl-datetime perl-digest-md5 \
    perl-json perl-json-xs perl-memory-process perl-time-hires perl-timedate
COPY --from=tools /tools/s5cmd /usr/local/bin/
COPY --from=tools /tools/lcov-2.6 /opt/lcov
ENV PATH="/opt/lcov/bin:${PATH}" COVERAGE_INDEXER_DIR=/opt/coverage-history
RUN genhtml --version && s5cmd --help | grep -q S3_ADDRESSING_STYLE

COPY --chmod=755 indexer.py /opt/coverage-history/indexer.py
COPY inputs.py pages.py s3.py history.py render.py line_coverage.py diff_reports.py /opt/coverage-history/
COPY assets/ /opt/coverage-history/assets/
COPY scripts/github.sh scripts/publish_s3.sh /opt/coverage-history/scripts/
RUN ln -s /opt/coverage-history/indexer.py /usr/local/bin/coverage-pages-indexer

CMD ["/usr/local/bin/coverage-pages-indexer"]
