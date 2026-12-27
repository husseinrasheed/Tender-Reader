# Tender Reader

Prepares tender documents on your own laptop so Claude can search them without
reading whole files. Work in progress: steps 1 to 6 of 8: the reader, search, the
connection to Claude, the folder watcher, the installer and the progress window.

## Install on Windows

Download this repository as a zip file and extract all of it. Then open a
terminal in the extracted folder and run:

```
powershell -ExecutionPolicy Bypass -File install.ps1
```

It needs 6 GB of free space and no administrator rights. It installs uv, Python,
Tesseract and the models for your user only, adds "Tender Reader" to the Start
menu, and ends with a test on a scanned Arabic page. Ollama is optional, and it
asks first. Run it again to update or repair.

At the end it shows how to connect Claude. To remove everything again:

```
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\Programs\TenderReader\uninstall.ps1"
```

The rest of this page is for working on the code.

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

## The window

```
uv run tender-reader-window
```

This is what the Start menu entry opens. It starts the service in the background
and shows each tender with its progress, the files that could not be read, and
buttons to open the folder, try failed files again, or pause. Closing it keeps
Tender Reader running next to the clock; right-click that icon to quit.
Remaining times come only from speeds measured on this computer. Until there are
any, it says "Estimating...". On Linux there is no tray icon.

## Run it

```
uv run tender-reader service
```

The service without a window. Keep the terminal open. It answers only this computer, and it watches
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
tests/windows/rehearse.sh PWSH EMPTY_FOLDER  # the installer, with Windows faked (Linux)
```
