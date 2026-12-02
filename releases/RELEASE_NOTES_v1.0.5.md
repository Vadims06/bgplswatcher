# BGP-LS Watcher v1.0.5

## Fixed

- A Link NLRI without Link Descriptor TLVs no longer resets the BGP-LS session. The NLRI is skipped and logged; the rest of the UPDATE and the topology already received are kept. This restores the v1.0.1 behaviour lost in v1.0.3.

## Release checks

- Every tag is built once, tested over a real BGP-LS session, published, tested again by its digest, and only then becomes `latest`.
- The image names its sources: `org.opencontainers.image.revision` (this repository) and `com.topolograph.gobgp.revision` (the GoBGP fork). The version is printed at start.

## Docker

```bash
docker pull vadims06/bgplswatcher:v1.0.5
```
