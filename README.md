# Tender Reader

Prepares tender documents on your own laptop so Claude can search them without
reading whole files. For how to use it, see the one-page
[user guide in English and Arabic](src/tender_reader/guide.pdf).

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
At the bottom are the user guide, the logs and "Start with Windows".
Remaining times come only from speeds measured on this computer. Until there are
any, it says "Estimating...". On Linux there is no tray icon.

## The summary card

Every tender gets a card made by simple rules. With [Ollama](https://ollama.com)
installed, a small model on the laptop adds scope, dates, submission, technical
and commercial points in the background, after the tender is ready to search.

```
uv run tender-reader card-model qwen3.5:4b    # or qwen3.5:2b with 8 GB of memory
uv run tender-reader card-model off
```

The model only points to text. Each quote is looked up on its page, and an item
whose quote is not there is dropped. The card is still marked "unverified".
New files, searches, the Pause button and a low battery interrupt the model. A search
does so only once for each part, so that a long chat cannot keep a card from finishing.
Models that run on Ollama's servers are refused. Without Ollama, or after 20
minutes, the card made by rules stays.

## When something goes wrong

- The logs are in `%LOCALAPPDATA%\TenderReader\logs`, at most 3 MB each. They
  hold names of tenders and files, never questions or document text.
- If the background service crashes, the window starts it again. After three
  crashes in an hour it asks the user.
- A file that crashed the reader twice is marked as failed, so the rest of the
  tender goes on.
- A damaged index is set aside and made again. Damaged settings go back to the
  usual ones.
- `tender-reader check` tests the installation.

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
uv run python scripts/measure_card.py qwen3.5:4b  # measure the local model's card
uv run python scripts/window_picture.py window.png  # a picture of the window (Linux)
uv run python scripts/time_tenders.py scan 50 qwen3.5:4b  # time both stages (Linux)
scripts/make_guide.sh  # the guide, from docs/guide.html (Linux)
tests/windows/rehearse.sh PWSH EMPTY_FOLDER  # the installer, with Windows faked (Linux)
```
