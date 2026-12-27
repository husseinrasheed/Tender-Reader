# Tender Reader

Prepares tender documents on your own laptop so Claude can search them without
reading whole files. Work in progress: steps 1 and 2 of 8, the reader and search.

## Try the reader

Needs [uv](https://docs.astral.sh/uv/) and Tesseract. The Arabic and English
data for Tesseract come with `download-models`.

```
uv sync
uv run tender-reader download-models      # once, about 1.3 GB, needs internet
uv run tender-reader read samples --show  # put your files in .\samples first
```

`--out FOLDER` saves the full result as JSON. The reader never writes to the
files it reads, and it does not use the network.

## Try the search

Each tender is one folder. Its index is kept in `%LOCALAPPDATA%\TenderReader`.

```
uv run tender-reader index "C:\path\to\NEPCO"                       # again later: only changes
uv run tender-reader search NEPCO "What is the bid bond?" --compare   # reranker off and on
uv run tender-reader reranker off                                    # the setting, on by default
```

## For developers

```
uv run pytest
uv run python scripts/make_fixtures.py    # rebuild the invented test files (Linux)
uv run python scripts/compare_rerankers.py  # measure search quality
```
