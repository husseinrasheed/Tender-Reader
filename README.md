# Tender Reader

Ask Claude about long tender documents without uploading them whole.

Tender Reader is a free app for Windows, with a Mac version in testing. It reads
your tender files on your own computer, scans included, in Arabic and English. Claude then looks up only the
passages it needs, and every result shows its file and page.

![Demo: a scanned tender goes into the folder, Claude is asked for the closing date and bid bond, and answers with the file and page](docs/demo.gif)

*Invented tender. The app window and search results are real, the chat is re-created, and the waiting time is shortened.*

[بالعربية](#بالعربية) · [User guide, one page, English and Arabic](src/tender_reader/guide.pdf) · [For developers](docs/developers.md)

> **Early version.** It has been used on very few computers so far. Always check
> important numbers, dates and prices on the page itself.

## What it does

- Watches a `Tenders` folder on your Desktop. Each folder in it is one tender.
- Reads PDF, Word, Excel, PowerPoint, images and emails. Scanned pages are read with OCR.
- Lets Claude search one tender, read a section, or look at a single page.
- Notices addenda. Only new or changed files are read again.
- Never changes your files.

![The window, with invented tenders](docs/window.png)

## Does it save Claude usage?

It should, most of all with specific questions. This is an estimate for one
scanned tender of 36 pages, calculated and not read from Claude's own usage figures:

| | Tokens, about |
|---|---|
| Attaching the whole PDF | up to 56,000 |
| A broad overview with Tender Reader | 26,000 |
| One specific question in a new chat | 3,700 |

Your numbers will differ. Scans need the most, because Claude looks at the page
to check numbers.

## Install on Windows

You need Windows on a 64-bit Intel or AMD computer, 6 GB of free space, and Claude
Desktop or Claude Code.
Administrator rights are normally not needed.

1. [Download the zip](https://github.com/husseinrasheed/tender-reader/archive/refs/heads/main.zip) and extract all of it.
2. Open the extracted folder, right-click an empty area and choose **Open in Terminal**.
3. Run this. It downloads about 1.3 GB of models and more for the programs, so it takes a while:

   ```
   powershell -ExecutionPolicy Bypass -File install.ps1
   ```

4. At the end it shows how to connect Claude Desktop or Claude Code.

The installer is not signed, so Windows or your company may warn about it or
block it. It asks whether you also want Ollama, which is optional: a small local
model that writes a better first summary. You can answer no.

Run the installer again to update or repair. To remove everything:

```
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\Programs\TenderReader\uninstall.ps1"
```

## Install on a Mac (in testing)

> **The Mac version is still in testing.** An automatic test installs and uses it on a
> Mac in the cloud, but nobody has used it with Claude Desktop on a Mac yet, so
> expect problems. [Tell us what happened](https://github.com/husseinrasheed/tender-reader/issues), also when it worked.

You need a Mac with an Apple chip (M1 or later), macOS 15 or later and 7 GB of free
space. Intel Macs do not work. No administrator rights or Homebrew are needed.

1. [Download the zip](https://github.com/husseinrasheed/tender-reader/archive/refs/heads/main.zip) and extract it.
2. Open Terminal, type `cd ` with a space, drag the extracted folder into the window and press Return.
3. Run this. At the end it shows how to connect Claude:

   ```
   bash mac/install.sh
   ```

4. Open **Tender Reader** from the Applications folder in your home folder. When
   macOS asks about the Desktop folder, choose **Allow**.

What is different from Windows: the app stays in the Dock instead of next to the
clock, it does not start by itself, and the installer does not offer Ollama. To
remove it, run `bash ~/.local/lib/TenderReader/uninstall.sh`.

## Use it

1. Copy a tender's folder into `Tenders` on your Desktop.
2. Wait for "HARBOR is ready to search".
3. Ask Claude, and name the tender: "Use Tender Reader. What must we hand in for HARBOR, and when?"

## Your documents

- The app itself sends your documents nowhere. It uses the internet only for installing.
- **What Claude looks up does go to Claude.** The passages and pages it asks for
  become part of your chat, like text you paste.
- The index in `%LOCALAPPDATA%\TenderReader` (on a Mac `~/.local/share/TenderReader`) holds the text of your tenders and
  is not encrypted. Protect it like the documents.

## Known limits

- Scans can be misread, and "5%" can become "905". Claude is told to check the
  page, but you should too.
- On Windows it has been used on Windows 11 only. Other versions may work.
- The window is in English only.
- It searches one tender at a time, on purpose, so that tenders are never mixed up.

Something does not work? [Open an issue](https://github.com/husseinrasheed/tender-reader/issues)
with the error text. Issues are public, so do not attach tenders, and remove
tender names from logs first.

## بالعربية

<div dir="rtl">

برنامج مجاني لويندوز، مع نسخة لأجهزة ماك <strong>ما زالت قيد التجربة</strong>، يجهّز ملفات العطاءات على جهازك، بما فيها الصفحات الممسوحة ضوئياً، بالعربية والإنجليزية. بعدها يبحث Claude عن المقاطع التي يحتاجها فقط بدلاً من قراءة الملف كاملاً، ويظهر مع كل نتيجة اسم الملف ورقم الصفحة.

1. نزّل الملف المضغوط من [هنا](https://github.com/husseinrasheed/tender-reader/archive/refs/heads/main.zip) وفك ضغطه.
2. افتح المجلد، واضغط بالزر الأيمن على مساحة فارغة، واختر <bdi>Open in Terminal</bdi>، ثم شغّل الأمر المذكور أعلاه. (خطوات ماك مذكورة أعلاه بالإنجليزية.)
3. انسخ مجلد العطاء إلى مجلد <bdi>Tenders</bdi> على سطح المكتب، وانتظر رسالة <bdi>"ready to search"</bdi>.
4. اسأل Claude واذكر اسم العطاء.

البرنامج لا يغيّر ملفاتك ولا يرسلها بنفسه إلى أي مكان، لكن المقاطع والصفحات التي يطلبها Claude تصبح جزءاً من محادثتك معه. هذه نسخة أولية، فتحقق دائماً من الأرقام والتواريخ والأسعار المهمة في الصفحة نفسها.

[دليل الاستخدام](src/tender_reader/guide.pdf)

</div>

## Licence

[MIT](LICENSE). The programs and models it downloads have their own licences.
An independent project, not made or endorsed by Anthropic. Claude is a trademark of Anthropic.
