# BGP-LS Watcher

Forwards BGP-LS messages from GoBGP to Topolograph watcher via gRPC.

## Configuration

Configure via `config.toml`:

```toml
[global.config]
  as = 64512
  router-id = "192.168.255.1"
  topolograph-watcher-endpoint = "localhost:50052"

[[neighbors]]
  [neighbors.config]
    neighbor-address = "10.0.255.1"
    peer-as = 65001
    topolograph-watcher-endpoint = "localhost:50052"
    passive-mode = false
```

## Usage

```bash
# Build
go build -o bgplswatcher

# Run (reads config.toml)
./bgplswatcher
```

## Docker

```bash
docker-compose up -d
```

#### Developing
To rebuild the image this repository should be placed in gobgp/cmd folder of the
[GoBGP fork](https://github.com/Vadims06/gobgp) checked out at the commit in `GOBGP_REF`.

`tests/protocol_test.py <image> <version> <report-dir>` runs a BGP-LS session against an image
and checks what it forwards. CI runs it on every push and publishes only a tag that passes it.


# Online Resources. Contacts
* Telegram group: [https://t.me/topolograph](https://t.me/topolograph)
* Main site: https://topolograph.com
* Docker version of site: https://github.com/Vadims06/topolograph-docker
* MCP: https://github.com/Vadims06/topolograph-mcp-server
* OSPFWatcher: https://github.com/Vadims06/ospfwatcher
* ISISWatcher: https://github.com/Vadims06/isiswatcher

## License
[MIT](LICENSE). The program is built together with [GoBGP](https://github.com/osrg/gobgp), which is under the Apache License 2.0.
