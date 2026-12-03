# Build stage
FROM golang:1.24.5-alpine AS builder

WORKDIR /app
# Copy gobgp root go.mod for replace directive
COPY go.mod go.sum ./
COPY api ./api
COPY pkg ./pkg
COPY proto ./proto
COPY internal ./internal
# Copy only bgplswatcher source files
COPY cmd/bgplswatcher/go.mod cmd/bgplswatcher/go.sum ./cmd/bgplswatcher/
COPY cmd/bgplswatcher/main.go ./cmd/bgplswatcher/
COPY cmd/bgplswatcher/config.toml ./cmd/bgplswatcher/
# Copy gobgp CLI source files
COPY cmd/gobgp ./cmd/gobgp

WORKDIR /app/cmd/bgplswatcher

# Install build dependencies
RUN apk add --no-cache git

# Download dependencies and update go.sum
RUN go mod download && go mod tidy

# Build bgplswatcher (force rebuild to ensure latest code)
ARG VERSION=dev
RUN CGO_ENABLED=0 GOOS=linux go build -a -ldflags "-X main.version=${VERSION}" -o bgplswatcher

# Build gobgp CLI (force rebuild to ensure latest code)
WORKDIR /app/cmd/gobgp
RUN CGO_ENABLED=0 GOOS=linux go build -a -o gobgp

# Final stage
FROM alpine:3.18

ARG VERSION=dev
ARG REVISION=unknown
ARG GOBGP_REVISION=unknown
LABEL org.opencontainers.image.version=$VERSION \
      org.opencontainers.image.revision=$REVISION \
      org.opencontainers.image.source=https://github.com/Vadims06/bgplswatcher \
      com.topolograph.gobgp.revision=$GOBGP_REVISION

WORKDIR /app

# Copy the binary and config from builder
COPY --from=builder /app/cmd/bgplswatcher/bgplswatcher .
COPY --from=builder /app/cmd/bgplswatcher/config.toml .
# Copy gobgp CLI to /usr/local/bin so it's in PATH
COPY --from=builder /app/cmd/gobgp/gobgp /usr/local/bin/gobgp

# Create non-root user
RUN adduser -D -u 1000 gobgp && \
    chown -R gobgp:gobgp /app && \
    chown gobgp:gobgp /usr/local/bin/gobgp

USER gobgp

ENTRYPOINT ["/app/bgplswatcher"]
