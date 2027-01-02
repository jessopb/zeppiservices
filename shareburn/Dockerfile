FROM golang:1.27-trixie AS modules
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download

# Both stages below compile dependencies before copying the source, so that only a
# dependency change repeats that slow step. Run the tests with: ./test.sh
FROM modules AS test
ENV GOFLAGS=-race CGO_CFLAGS="-O0 -g0"
RUN go build github.com/mattn/go-sqlite3 golang.org/x/crypto/argon2 net/http/httptest html/template
COPY . .
RUN test -z "$(gofmt -l . | tee /dev/stderr)" && go vet ./... && go test -parallel 2 -timeout 3m ./...

FROM modules AS build
ENV CGO_ENABLED=1 \
    GOFLAGS="-trimpath -tags=netgo,osusergo,timetzdata,sqlite_omit_load_extension"
RUN go build github.com/mattn/go-sqlite3 golang.org/x/crypto/argon2 net/http/httptest html/template
COPY . .
RUN go build -o /out/shareburn -ldflags '-s -w -linkmode external -extldflags "-static"' . \
    && mkdir /out/data

FROM scratch
COPY --from=build /out/shareburn /shareburn
# A new named volume copies its ownership from this directory.
COPY --from=build --chown=10001:10001 /out/data /data
ENV SHAREBURN_DATABASE_PATH=/data/shareburn.sqlite \
    GOMEMLIMIT=384MiB
USER 10001:10001
ARG REVISION=unknown
LABEL org.opencontainers.image.revision="${REVISION}"
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD ["/shareburn", "healthcheck"]
ENTRYPOINT ["/shareburn"]
