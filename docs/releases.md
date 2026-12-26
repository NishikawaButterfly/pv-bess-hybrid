# Releases

A release is a tag `vX.Y.Z` on `main` with a section in the [changelog](../CHANGELOG.md) and these files on its [page](https://github.com/NishikawaButterfly/pv-bess-hybrid/releases):

| File | What it is |
| --- | --- |
| `pv_bess_hybrid-X.Y.Z-py3-none-any.whl` | The package, with the page of the API |
| `pv_bess_hybrid-X.Y.Z.tar.gz` | The source archive of the package |
| `pv-bess-hybrid-X.Y.Z.cdx.json` | The packages that it needs, with versions and licenses: a software bill of materials in the CycloneDX format |
| `SHA256SUMS` | The SHA-256 of the other three |

Version 0.1.0 has none of them. A [workflow](../.github/workflows/release.yml) builds the files from the tagged commit, so they do not depend on anybody's computer.

## Install a release

```bash
python -m pip install "pv-bess-hybrid[api,xlsx] @ https://github.com/NishikawaButterfly/pv-bess-hybrid/releases/download/v0.2.0/pv_bess_hybrid-0.2.0-py3-none-any.whl"
```

Leave out `api` or `xlsx` if you do not need the server or the workbook. The package is not on PyPI, so do not install it from there by its name.

`pip` chooses the newest versions of the dependencies that the package accepts. The bill of materials has those that the release was built and run with. `requirements.txt`, `requirements-api.txt` and `requirements-xlsx.txt` pin the direct ones.

## Check a release

The checksums show that a download is complete:

```bash
sha256sum --check SHA256SUMS
```

They come from the same page as the files, so they do not show who made them. The signed provenance does. With the [GitHub CLI](https://cli.github.com/):

```bash
gh attestation verify pv_bess_hybrid-0.2.0-py3-none-any.whl --repo NishikawaButterfly/pv-bess-hybrid
```

It passes only if a workflow of this repository built that very file, and it names the workflow and the tag.

## Make a release

1. In a pull request, raise the version in `pyproject.toml`, give the changelog section its version, date and link, and run the outputs of the user guide again. `tests/test_release.py` fails while two places disagree on the version.
2. Merge it, and wait for CI on `main`.
3. Push an annotated tag `vX.Y.Z` on the merge commit. The workflow refuses a tag that is not the version of the package. It installs the package in an empty environment, solves the sample with it, and leaves the files in a draft release.
4. Write the notes of the draft, with what a user of the earlier version has to know, and publish it.

A tag and its files do not change after that. A mistake gets a new version.
