# BGP-LS Watcher v1.0.6

## Fixed

- A lost BGP-LS session no longer reports the whole topology as down. The last known topology is kept while the session is away; after it returns, only routes the router no longer announces are withdrawn, on End-of-RIB or after `stale_hold_sec` seconds (default 120).

## Docker

```bash
docker pull vadims06/bgplswatcher:v1.0.6
```
