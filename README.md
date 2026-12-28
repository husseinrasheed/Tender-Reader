# Tender Reader

Ask Claude about long tender documents without uploading them whole.

Tender Reader is a free Windows app. It reads your tender files on your own
laptop, scans included, in Arabic and English. Claude then looks up only the
passages it needs, and every result shows its file and page.

![The window, with invented tenders](docs/window.png)

[بالعربية](#بالعربية) · [User guide, one page, English and Arabic](src/tender_reader/guide.pdf) · [For developers](docs/developers.md)

> **Early version.** It has been used on very few computers so far. Always check
> important numbers, dates and prices on the page itself.

## What it does

- Watches a `Tenders` folder on your Desktop. Each folder in it is one tender.
- Reads PDF, Word, Excel, PowerPoint, images and emails. Scanned pages are read with OCR.
- Lets Claude search one tender, read a section, or look at a single page.
- Notices addenda. Only new or changed files are read again.
- Never changes your files.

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

## Install

You need Windows 11, 6 GB of free space, and Claude Desktop or Claude Code.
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

## Use it

1. Copy a tender's folder into `Tenders` on your Desktop.
2. Wait for "HARBOR is ready to search".
3. Ask Claude, and name the tender: "Use Tender Reader. What must we hand in for HARBOR, and when?"

## Your documents

- The app itself sends your documents nowhere. It uses the internet only for installing.
- **What Claude looks up does go to Claude.** The passages and pages it asks for
  become part of your chat, like text you paste.
- The index in `%LOCALAPPDATA%\TenderReader` holds the text of your tenders and
  is not encrypted. Protect it like the documents.

## Known limits

- Scans can be misread, and "5%" can become "905". Claude is told to check the
  page, but you should too.
- The window is in English only.
- It searches one tender at a time, on purpose, so that tenders are never mixed up.

Something does not work? [Open an issue](https://github.com/husseinrasheed/tender-reader/issues)
with the error text. Issues are public, so do not attach tenders, and remove
tender names from logs first.

## بالعربية

<div dir="rtl">

برنامج مجاني لويندوز 11 يجهّز ملفات العطاءات على جهازك، بما فيها الصفحات الممسوحة ضوئياً، بالعربية والإنجليزية. بعدها يبحث Claude عن المقاطع التي يحتاجها فقط بدلاً من قراءة الملف كاملاً، ويظهر مع كل نتيجة اسم الملف ورقم الصفحة.

1. نزّل الملف المضغوط من [هنا](https://github.com/husseinrasheed/tender-reader/archive/refs/heads/main.zip) وفك ضغطه.
2. افتح المجلد، واضغط بالزر الأيمن على مساحة فارغة، واختر <bdi>Open in Terminal</bdi>، ثم شغّل الأمر المذكور أعلاه.
3. انسخ مجلد العطاء إلى مجلد <bdi>Tenders</bdi> على سطح المكتب، وانتظر رسالة <bdi>"ready to search"</bdi>.
4. اسأل Claude واذكر اسم العطاء.

البرنامج لا يغيّر ملفاتك ولا يرسلها بنفسه إلى أي مكان، لكن المقاطع والصفحات التي يطلبها Claude تصبح جزءاً من محادثتك معه. هذه نسخة أولية، فتحقق دائماً من الأرقام والتواريخ والأسعار المهمة في الصفحة نفسها.

[دليل الاستخدام](src/tender_reader/guide.pdf)

</div>

## Licence

[MIT](LICENSE). The programs and models it downloads have their own licences.
An independent project, not made or endorsed by Anthropic. Claude is a trademark of Anthropic.
