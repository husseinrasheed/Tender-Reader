# Tender Reader

Prepares tender documents on your own laptop so Claude can search them without
reading whole files. Work in progress: steps 1 to 3 of 8: the reader, search and
the connection to Claude.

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

## Connect Claude

Start the service and keep its window open. It answers only this computer.

```
uv run tender-reader service
```

**Claude Desktop:** make the extension, then open the file it names (or drag it
into Settings > Extensions). The first start downloads its small Python package.

```
uv run python scripts/pack_connector.py
```

**Claude Code:** run this once, with the real path to this folder.

```
claude mcp add --scope user tender-reader -- uv run --directory "C:\path\to\Tender-Reader\connector" --frozen server.py
```

Then ask: "Give me an overview of the NEPCO tender." What the tools return goes
to Claude as part of your conversation. The files themselves stay on your laptop.

## For developers

```
uv run pytest
uv run python scripts/make_fixtures.py    # rebuild the invented test files (Linux)
uv run python scripts/compare_rerankers.py  # measure search quality
```
