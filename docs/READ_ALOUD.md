# Read aloud in Reader and Editor

R12 is partial. The desktop controls, local voice discovery, text selection and synthesis to memory have automated coverage. Physical audio output, listening quality, clean Windows installations and natural pauses on real audio devices still need testing. Sound may be audible to others. Use trusted sample text and a private listening environment.

## Try it

1. Open the supplied library report in Reader. Select “The library is open today.” Choose **Read aloud** near the bottom or press **Ctrl+Shift+L**. Opening the panel must leave the passage blank and the device silent.
2. Choose **Selected text**, a voice and a speed. Click **Play** only when ready. Compare the passage with the selected sentence. Pause and resume during a longer page. Check **Stop** before the next passage. **Close** or Escape ends the reading session.
3. Try **Current page**, **Whole document** and, on an interior page, **From here to the end**. Compare the page and passage counters with the content. The whole report should read pages 1 and 2 and skip the image-only third page. Verify that the original page, zoom, selection and pending edits are unchanged. Repeat in Editor.
4. On a machine without an eligible voice, verify that the explanation is visible and Play stays disabled. Missing audio output should give a local error. No other provider should take over.

Use Windows Desktop David or Zira for US English. Only locally installed profiles matching the tested Windows configuration are accepted. Speed is relative to the installed engine. The app does not install voices, change system sound settings, store audio or forward the document to a speech service.

## Scope and limits

This workflow adapts [Okular's page, document and transport controls](https://docs.kde.org/stable_kf6/en/okular/okular/menutools.html) to a single panel. The controls use native Qt focus navigation. Keyboard users can tab to a button and press Space or Return. The document stays in place. Close the panel to resume editing or navigation.

Speech is based on text extraction. Check critical numbers, symbols, columns and pronunciation against the original. Font mappings can differ from the visible glyphs. The page order is positional and does not use accessibility tags. No automatic language switching, table semantics, form values, background listening, OCR speech or synchronised word highlighting. A refused page stops the current request. Empty pages are counted separately. A selection must match consecutive words exactly. Unsupported annotations, uncertain clipping, artwork over the text, invisible layers and some rotated or dense content can prevent speech. These checks cannot certify visibility or sanitise a PDF.

The serial PDF worker checks the document revision, source identity, copy permission and page. It reuses the [Word visibility checks](WORD.md#text-on-a-matching-background). It accepts at most 64,000 characters, 8,192 paint records and 4,096 word probes per page. The speech worker receives one plain passage of up to 256 UTF-16 code units at a time, with an explicit voice ID and speed. [Microsoft's speech flags](https://learn.microsoft.com/en-us/previous-versions/windows/desktop/ms717252(v=vs.85)) disable XML interpretation. [SetOutput](https://learn.microsoft.com/en-us/previous-versions/windows/desktop/ms719788(v=vs.85)) routes explicit playback to the default audio device. The test worker uses a private memory stream and verifies the output object. Neither route retries using the other.

## Evidence on 29 December 2026

Windows 11 Pro x64, build 22631. Run from source after building the native adapters. PowerShell example for the silent checks follows.

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.venv/Scripts/python -B -X faulthandler -W error -m pytest -q tests/test_narration.py tests/test_speech_service.py tests/test_speech_native.py tests/test_read_aloud.py tests/test_word_clip.py tests/test_word_grid.py tests/test_docx_export.py tests/test_docx_reference.py tests/test_word_highlight.py
```

A combined run had one timeout observing a mock failure with an anonymous completion callback. The isolated cases passed. The test now captures Qt signals directly with QSignalSpy. Three combined runs passed 210 tests each in 11.28, 11.55 and 11.58 seconds. See build/narration4.log through build/narration6.log. Inspected light and dark panels at 100% and 150%. Shortened the visible voice name after a clipped locale at 150%. The full installed name is available on the list item.

Tests cover selection, multi-page progress, both installed voices with synthetic text and verified in-memory PCM, pause and stop, no provider, missing endpoint simulation, a stalled synthetic voice, errors without echoed text, changing tabs, lost document, stale callback, parent teardown and unchanged originals. Independent mock review found a Stop request could leave an unsent passage queued and an old reply could reach a deleted dialog. Both regressions now pass. See build/narration-review/{queued,recheck,revoke}.py. Mock poll timeout was about 283 ms before process cleanup. This is not measured audible stop latency.

The opt-in packaged test is `python -B -m tests.frozen_speech --bundle dist/<revision>/XpeditePdf`. It uses a text-free two-page fixture, checks initial control state, inspects the idle probe process and closes the dialog without pressing Play. An unobserved voice stays unverified.
Packaged Reader f189a1d passed the idle test with Microsoft David Desktop, see build/speech-ui/run-xakn78dm/verified.json. The text-free fixture remained unchanged. No physical audio output tested.
After 9838c2a, [spot ink and unsupported colour checks](WORD.md#nonprinting-spot-colours) stop playback before sending the page to a voice. The supported ticket has a full black eight-digit identifier. Its variant with four nonprinting digits is refused. These tests exercise passage extraction without audible output.
