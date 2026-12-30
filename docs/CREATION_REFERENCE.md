# Creating a PDF from postcards or blank sheets

## Owner check

Use the two numbered postcards in the sample kit, or run the [generator](../benchmarks/photos.py) from the project root. It draws the fictional destinations locally with Pillow, fixed random seeds and Bitstream Vera Bold from the development copy of ReportLab. The title lettering is part of the artwork. No downloads or personal photographs are needed. An optional output folder replaces the default `build/examples`. Repeating the command preserves identical files and refuses to overwrite changed files.

```powershell
.venv/Scripts/python -m benchmarks.photos
```

1. In Reader or Editor, choose **Create PDF…** or press **Ctrl+N**. Choose **From images**, then **Add images…**.
2. Put **01 Mistral Bay.jpg** above **02 Ember Peak.png** using **Move up** or **Move down**. Choose **Create PDF…**, supply an unused filename and open the result.
3. The first sheet should be landscape, 6 × 4 inches, with an upright lighthouse on the left, a boat and a sunset. The second should be portrait, 5 × 7.5 inches, with a crescent moon at top right, a cabin below the mountain and a translucent shadow around the rounded card.
4. Repeat with the order reversed. The sheets and artwork should move together. For a separate blank document choose **Blank pages**, **A4**, **Landscape** and three pages. Check all three sheets.

**JPEG metadata is retained.** A photo may include location or camera details. Use the synthetic samples for this check. Text on an imported image remains pixels until a separate recognition step.

| Sample | Encoded dimensions | Resolution | PDF dimensions | Input bytes |
|---|---:|---:|---:|---:|
| 01 Mistral Bay.jpg | 720 × 1,080, EXIF orientation 6 | 180 dpi | 432 × 288 pt | 129,144 |
| 02 Ember Peak.png | 720 × 1,080 RGBA | 144 dpi | 360 × 540 pt | 100,948 |

## Independent engine verification

Run the [reference suite](../tests/test_creation_reference.py) in PowerShell. On 28 December 2026, **36 tests passed in 1.12 s** on the Windows source tree after `2ce4117`. The tested `core/creation.py` SHA-256 prefix was `7aa98e22`. Both Ruff checks passed.

```powershell
.venv/Scripts/python -m pytest -q -W error --tb=short tests/test_creation_reference.py
.venv/Scripts/ruff check benchmarks/photos.py tests/test_creation_reference.py
.venv/Scripts/ruff format --check benchmarks/photos.py tests/test_creation_reference.py
```

* Two blank cases cover US Letter portrait and three 841.89 × 595.28 pt landscape sheets. PDFium found no page objects and rendered solid white. Strict pypdf found no text or image resources. The page boxes and independently measured dimensions must match within 0.001 pt.
* One ordered import uses the mountain, coast, mountain again and a renamed copy of the coast. The test resolves each actual PDF image draw through pypdf. It finds four distinct page dictionaries sharing just two image objects. JPEG compressed bytes match the input and the decoded PDF soft mask matches every source alpha sample. The input files remain byte-identical.
* Sixteen cases cover all eight EXIF rotations and reflections for RGB JPEG and RGBA PNG. The source pattern has asymmetric coloured regions and transparent PNG areas. The reference uses explicit Pillow transpose operations for each orientation. For square resolution, PDFium renders each full sheet at the input resolution. All JPEG pixels must match the independently decoded input. White compositing of a soft mask allows at most one level per RGB channel.
* Six cases cover grayscale JPEG, bilevel PNG, grayscale and RGB PNG with a transparent colour, grayscale with alpha and a palette with partial transparency. The bilevel soft masks use CCITT compression. The test decodes the TIFF wrapper returned by pypdf before comparing the alpha bytes.
* Eleven cases check missing resolution with and without EXIF orientation, unequal horizontal and vertical densities, unitless EXIF metadata, and inch or centimetre units in EXIF and JFIF. Physical JFIF density takes priority over conflicting EXIF. For unequal densities, the checks compare physical page sizes, preserved image or mask data and five colour samples at normalised positions.

### What failed first

The first 26-case run had two failures. A JPEG containing only an EXIF orientation tag reported synthetic 72 dpi through Pillow, giving a 144 × 240 pt page instead of 108 × 180 pt at the 96 dpi fallback. A second JPEG specified 180 and 120 pixels per inch along different axes using EXIF rational values. Pillow's convenience resolution repeated the first axis and the importer's numeric type check rejected the computed dimensions. Reading explicit JFIF or EXIF values with physical units and converting both axes separately fixed both regressions.

The two-postcard PDF preserved all 129,144 JPEG bytes. All 777,600 displayed JPEG pixels matched exactly. The PNG soft mask matched exactly, including its transparent cut edge and shadow. On white, 6,120 translucent pixels differed from Pillow by one channel level. No other pixels differed. Both rendered postcards were inspected visually.

## Local performance

Windows 11 x64 build 22631, Core i9-12900KF, 64 GiB RAM, Python 3.13.6, PyMuPDF 1.28.2, Pillow 13.0.0, ReportLab 5.2.0, pypdfium2 5.16.1 and pypdf 7.4.2. A fresh source process for each engine on a warm local filesystem created blank documents first, then imported the two postcards in numerical order. The 20-page case ran separately, repeating the pair ten times. Each group used one warmup and 20 timed calls to `core.creation.create`, each writing a different new file. Timings include input checks, generation, internal reopen checks and final publication. Independent pypdf and PDFium checks followed the timed runs and passed on all 105 PDFs, including warmups.

| Engine SHA-256 prefix | Workload | Median | Nearest-rank p95 | File size | Process working set before / after | Process peak to date |
|---|---|---:|---:|---:|---:|---:|
| `b80cb0e3` | Three landscape blanks | 6.535 ms | 7.142 ms | 852 bytes | 48.47 / 49.69 MiB | 49.69 MiB |
| `b80cb0e3` | Both postcards | 48.007 ms | 50.434 ms | 217,692 bytes | 49.69 / 54.68 MiB | 61.91 MiB |
| `10d8f321` | Three landscape blanks | 7.825 ms | 8.176 ms | 852 bytes | 48.61 / 49.76 MiB | 49.76 MiB |
| `10d8f321` | Both postcards | 55.260 ms | 56.824 ms | 217,692 bytes | 49.77 / 54.97 MiB | 62.47 MiB |
| `10d8f321` | 20 alternating postcards | 60.621 ms | 62.484 ms | 222,733 bytes | 50.58 / 56.96 MiB | 64.67 MiB |

Revision `10d8f321` adds internal render signatures, JPEG stream verification and sharing of identical images. The two-page median increased by 7.253 ms. Adding 18 duplicate sheets took 5.361 ms more at the median and added 5,041 bytes. Every 20-page output had 20 distinct page dictionaries and exactly two image objects. All 420 repeated pages passed the same full-resolution image, compressed JPEG or alpha-mask checks. The tests do not establish throughput or peak memory for 20 distinct photographs.

The local `report.json` files and sample PDFs are under `build/photocheck`. The initial pair of groups is in `perf-mupc51hh`, the second in `perf-pai7obg7` and the repeated-image run in `perf-8360crdk`. The first visual comparison is in `sample-_o_u_9oo`. The [creation benchmark](../benchmarks/creation.py) provides a separate repeatable timing probe. Desktop controls, packaged builds, printers, colour-managed profiles and clean-machine behaviour require separate verification.
