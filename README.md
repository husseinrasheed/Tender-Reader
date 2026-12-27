# Tender Reader

Prepares tender documents on your own laptop so Claude can search them without
reading whole files. Work in progress: step 1 of 8, the reader.

## Try the reader

Needs [uv](https://docs.astral.sh/uv/) and Tesseract with Arabic (`ara`),
English (`eng`) and orientation (`osd`) data.

```
uv sync
uv run tender-reader download-models      # once, about 670 MB, needs internet
uv run tender-reader read samples --show  # put your files in .\samples first
```

`--out FOLDER` saves the full result as JSON. The reader never writes to the
files it reads, and it does not use the network.

## For developers

```
uv run pytest
uv run python scripts/make_fixtures.py    # rebuild the invented test files (Linux)
```
