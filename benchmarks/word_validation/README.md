# Check Word documents independently

Optional test harness for small generated documents. Keep the build and test dependencies separate from Reader and Editor. The application needs neither Office nor .NET. Tested with .NET SDK 9.0.304, runtime 9.0.8 and DocumentFormat.OpenXml 3.5.1.

From the repository root, first create the two-page synthetic fixture and a DOCX with the project interpreter. Use a new directory for each run.

```powershell
@'
import tempfile
from pathlib import Path
from tests.test_docx_reference import source
from tests.test_docx_export import convert
folder = Path(tempfile.mkdtemp(prefix="word-sample-", dir="build")).resolve()
pdf, out = folder / "Report.pdf", folder / "Report.docx"
source(pdf)
convert((pdf,out))
print(out)
'@ | .venv/Scripts/python -B -
```

Run the following from this directory using a test environment. Replace the sample path with the absolute path printed above. Do not pass untrusted documents.

```powershell
dotnet restore OpenXmlTrial.csproj --configfile NuGet.Config --locked-mode
dotnet build OpenXmlTrial.csproj --no-restore -c Release
dotnet bin/Release/net9.0/OpenXmlTrial.dll "C:\path\to\Report.docx"
```

The harness accepts one or more fixture paths up to 8 MiB each. It validates Office 2007 and 2021 schemas, inserts a paragraph into an in-memory copy, saves and reopens it, removes the paragraph and compares text hashes and counts with the starting state. A deliberately invalid control must fail. An invalid sample makes the command exit with an error. Treat the JSON report as private. It includes local paths. See [Word export results](../../docs/WORD.md) for separate reading order and Writer layout checks.
