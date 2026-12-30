# Called by the isolated tests after checking the owned application path.
# Old private bundles retain the original format order and shorter label.
$supportsWebP = [IO.File]::Exists((Join-Path (Split-Path -LiteralPath $Executable) 'notices\WEBP.md'))
$supportsMarkdown = [IO.File]::Exists((Join-Path (Split-Path -LiteralPath $Executable) 'notices\mistune\LICENSE'))
$supportsSVG = [IO.File]::Exists((Join-Path (Split-Path -LiteralPath $Executable) 'notices\svg2pdf-py\LICENSE'))
$singlePageFormats = if ($supportsSVG) { 'PNG, JPEG, SVG and lossless WebP' } elseif ($supportsWebP) { 'PNG, JPEG and lossless WebP' } else { 'PNG and JPEG' }
$supportsPptx = [IO.File]::Exists((Join-Path (Split-Path -LiteralPath $Executable) 'notices\python-pptx\LICENSE'))
$supportsOdt = [IO.File]::Exists((Join-Path (Split-Path -LiteralPath $Executable) 'notices\ODT.md'))
$supportsOdp = [IO.File]::Exists((Join-Path (Split-Path -LiteralPath $Executable) 'notices\ODP.md'))
$supportsEpub = [IO.File]::Exists((Join-Path (Split-Path -LiteralPath $Executable) 'notices\EPUB.md'))
$supportsHtml = [IO.File]::Exists((Join-Path (Split-Path -LiteralPath $Executable) 'notices\HTML.md'))
$rangeFormats = if ($supportsHtml) { 'PDF, DOCX, ODT, PPTX, ODP, EPUB, HTML, Markdown (MD), TIFF, TXT and JSON' } elseif ($supportsEpub) { 'PDF, DOCX, ODT, PPTX, ODP, EPUB, Markdown (MD), TIFF, TXT and JSON' } elseif ($supportsOdp) { 'PDF, DOCX, ODT, PPTX, ODP, Markdown (MD), TIFF, TXT and JSON' } elseif ($supportsOdt) { 'PDF, DOCX, ODT, PPTX, Markdown (MD), TIFF, TXT and JSON' } elseif ($supportsPptx) { 'PDF, DOCX, PPTX, Markdown (MD), TIFF, TXT and JSON' } elseif ($supportsMarkdown) { 'PDF, DOCX, Markdown (MD), TIFF, TXT and JSON' } else { 'PDF, DOCX, TIFF, TXT and JSON' }
$supportsOds = [IO.File]::Exists((Join-Path (Split-Path -LiteralPath $Executable) 'notices\ODS.md'))
$tableFormats = if ($supportsOds) { 'XLSX, ODS and CSV' } else { 'XLSX and CSV' }
$exportLabel = "$singlePageFormats export the current page. $tableFormats review one ruled table on the current page." + [char]10 +
    "$rangeFormats use a page range." + [char]10 +
    'TIFF saves 144 dpi RGB page images with lossless compression.'
