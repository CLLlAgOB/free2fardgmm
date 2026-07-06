FROM alpine:latest@sha256:4bcff63911fcb4448bd4fdacec207030997caf25e9bea4045fa6c8c44de311d1

RUN apk --no-cache add bash curl openssl

WORKDIR /certs

COPY --chmod=0755 generate-certs.sh ./generate-certs.sh

ENTRYPOINT ["./generate-certs.sh"]
