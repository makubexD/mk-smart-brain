FROM golang:1.27.5-alpine AS build
WORKDIR /src
COPY go.mod main.go ./
RUN go mod tidy && CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /spike .

FROM scratch
COPY --from=build /spike /spike
USER 65534
EXPOSE 8000
CMD ["/spike"]
