# Optional offline translation pack for Windows x64

Run *powershell -NoProfile -File .\Install.ps1* from this trusted folder as the
desktop user. This downloads Python, native libraries and two language packs
directly from their publishers, checks SHA-256 and runs two synthetic examples.
The installed copy performs CPU inference locally. No translation API or
account is used. Check all machine translations before relying on them.
Close Reader and Editor before removing the installed folder at
%LOCALAPPDATA%\PDFToRuleThemAll\translation\v1.

## Model credits

Helsinki-NLP, University of Helsinki, OPUS-MT.
[English to Spanish](https://huggingface.co/Helsinki-NLP/opus-mt-en-es) and
[Spanish to English](https://huggingface.co/Helsinki-NLP/opus-mt-es-en)
list Apache-2.0. CristianRojaas converted and quantised the models to
CTranslate2 int8. The
[en-es](https://huggingface.co/CristianRojaas/opus-mt-en-es-ct2-int8) and
[es-en](https://huggingface.co/CristianRojaas/opus-mt-es-en-ct2-int8)
conversion cards list [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The downloaded files are unchanged. The pinned revisions and conversion details
are retained in manifest.json and each model's README. No endorsement is implied.

## Computational dependencies

- [CPython 3.13.17](https://www.python.org/downloads/release/python-31317/) embeddable distribution, see runtime/LICENSE.txt.
- [CTranslate2 4.9.5](https://github.com/OpenNMT/CTranslate2/blob/v4.9.5/LICENSE), MIT source.
- [SentencePiece 0.2.3](https://github.com/google/sentencepiece/blob/master/LICENSE), Apache-2.0.
- [NumPy 2.5.5](https://numpy.org/doc/stable/license.html), BSD-3-Clause and bundled notices.
- [PyYAML 6.0.5](https://github.com/yaml/pyyaml/blob/main/LICENSE), MIT.
- Wheel metadata and available notices are under runtime/*.dist-info. Third-party
  binaries in upstream wheels include Intel OpenMP and NVIDIA cuDNN components.
  Dependency redistribution review is open. Do not bundle the downloaded
  runtime or models in a release until the review is complete.
