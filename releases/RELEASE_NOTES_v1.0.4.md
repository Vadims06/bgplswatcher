# BGP-LS Watcher v1.0.4

## Changes

- Added support for the BGP-LS Prefix Metric TLV (1155). The prefix metric now
  round-trips through GoBGP, so external/stub prefix costs are preserved end-to-end
  instead of being reported as 0.

## Docker

```bash
docker pull vadims06/bgplswatcher:v1.0.4
```

Integration tests (IS-IS and OSPF, P2P and transit, BGP-LS and GRE modes) pass against this build.
