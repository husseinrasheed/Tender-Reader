# Tender Reader

Prepares tender documents on your own laptop so Claude can search them without
reading whole files. Work in progress: steps 1 to 4 of 8: the reader, search, the
connection to Claude and the folder watcher.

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

## Run it

```
uv run tender-reader service
```

Keep the window open. The service answers only this computer, and it watches
`Tenders` on your Desktop. Put each tender in a folder of its own there. Work
starts 30 seconds after the last change. Files you add, change, rename or delete
later are followed too.

A deleted tender disappears from Claude at once. Its index and saved summary are
kept for 30 days, in case the folder comes back.

```
uv run tender-reader folder                      # show the watched folder
uv run tender-reader folder "D:\Work\Tenders"    # watch another one
uv run tender-reader folder --desktop            # back to the Desktop
```

## Connect Claude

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
