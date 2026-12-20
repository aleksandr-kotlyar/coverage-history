FROM python:3.12-alpine

WORKDIR /work

COPY --chmod=755 indexer.py /opt/coverage-history/indexer.py
COPY inputs.py pages.py s3.py history.py render.py line_coverage.py diff_reports.py /opt/coverage-history/
COPY assets/ /opt/coverage-history/assets/
RUN ln -s /opt/coverage-history/indexer.py /usr/local/bin/coverage-pages-indexer

ENTRYPOINT ["/usr/local/bin/coverage-pages-indexer"]
