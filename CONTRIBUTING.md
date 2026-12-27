# Contributing to Nepali Reader

Reports from people who use NVDA with Nepali documents every day are the most useful help of all. You do not need to write code.

## Report something that reads wrong

Open an [Issue](https://github.com/SuyogDhungel/nepaliReader/issues) with:

1. what NVDA said, and what the document really says;
2. the app you were reading in (Chrome, Word, Adobe Reader and so on);
3. your NVDA version and Nepali Reader version.

If you can, add the page and the log, `%APPDATA%\nvda\nepaliReader\diag.log`. Issues are public and the log notes what was read, so leave out private documents and check the log first.

## Change the code

1. Fork the repository and create a branch.
2. The add-on is in `source/addon`, the tests are in `source/tests`.
3. From the `source` folder, run the tests that cover your change, for example `python tests/regressions.py`. They run without NVDA.
4. Build with `python build.py` and try the add-on in NVDA.
5. Open a pull request that says what changed and how you tested it.

## Rules of the project

- Reading must keep working offline. Only the update check, opening a web PDF, and a problem report the user chooses to send use the internet.
- English text must stay English.
- With Nepali mode off, NVDA must behave exactly as it does without the add-on.
- Only add code, word lists and fonts that may be shared under a license that fits this project.

Contributions are licensed under GPL-2.0, like the rest of the project.
