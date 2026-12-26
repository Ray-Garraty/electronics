# copperhead provenance

Pinned upstream: https://github.com/copperheadhq/copperhead

- Commit: `30788dbfe7d3631bcf2da59663027f28a58890`
- Version: `0.15.1`
- License: `Apache-2.0` (see `LICENSE` and `NOTICE` in this directory)
- Source snapshot (git archive of the commit) sha256:
  `74d54a88543aa2394a3959614f182a12f522985cc039cbf3077ad5d298433908`
- Source `package.json` sha256:
  `129b650f1d3eb6266ceaa20f1131a72319ff2b3494736894a88b11a85f85fbc5`

## Installed artifact

The operator decision D-15 (plan 019) keeps the repository free of the upstream
source tree, documentation and sample images. The pinned npm publication of the
same commit is installed into the user-space prefix by
`scripts/provision/dev_pc/toolchain.sh node`:

- Tarball URL: `https://registry.npmjs.org/copperhead/-/copperhead-0.15.1.tgz`
- Tarball sha256:
  `6c77aac8db582ee56e700861604fc82e75d01ce84e056e71cfd57b5feb2c9632`
- npm integrity:
  `sha512-FWKu0LEIGA1Z1964MyKeDzOH0E6txRRipN6ql1fa9jGDBTIYHojgTW2NGICGytluO1++qfHxz/ejUKm2ZX5/Tw==`
- Installed `dist/cli.js` sha256 (identical to the source build):
  `b0fa9f5073536431c51586e45252a92b98dd6f3df5029e135e6defb786db9459`

## Deterministic build from the source snapshot

Reproduce the installed CLI from the pinned source with the pinned runtime
(Node `v26.15.1`, npm `11.21.3`):

```sh
npm ci
npm run build
```

The build emits `dist/cli.js` with the same sha256 as the published package
above. Provisioning verifies the Node tarball and copperhead tarball sha256
before installation; no step requires sudo.
