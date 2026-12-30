// Scope: generated, small local fixtures. No original is opened for writing.
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using DocumentFormat.OpenXml;
using DocumentFormat.OpenXml.Packaging;
using DocumentFormat.OpenXml.Validation;
using W = DocumentFormat.OpenXml.Wordprocessing;

const string Marker = "WORD-EDIT-CANARY-40DB21";
const int MaxBytes = 8 << 20;
if (args.Length == 0)
{
    Console.Error.WriteLine("Pass small generated .docx fixtures only.");
    return 2;
}

static string Hash(byte[] bytes) => Convert.ToHexString(SHA256.HashData(bytes));
static W.Body Body(WordprocessingDocument doc) =>
    doc.MainDocumentPart?.Document?.Body ?? throw new InvalidDataException("No Word document body.");

static Schema Validate(WordprocessingDocument doc, FileFormatVersions version)
{
    const int maximum = 4096;
    var errors = new OpenXmlValidator(version) { MaxNumberOfErrors = maximum }
        .Validate(doc).Select(error => new Finding(
            error.Id, error.ErrorType.ToString(), error.Part?.Uri?.ToString(),
            error.Path?.XPath, error.Description)).ToArray();
    return new Schema(version.ToString(), errors.Length, errors.Length == maximum,
        errors.GroupBy(e => e.Id ?? "(unknown)").ToDictionary(e => e.Key, e => e.Count()),
        errors.GroupBy(e => e.Id)
        .Select(group => group.First()).Take(8).ToArray());
}

static Details Inspect(MemoryStream bytes)
{
    bytes.Position = 0;
    using var doc = WordprocessingDocument.Open(bytes, false,
        new OpenSettings { AutoSave = false, MaxCharactersInPart = 16 << 20 });
    if (doc.DocumentType != WordprocessingDocumentType.Document)
        throw new InvalidDataException("Expected a normal Word document.");
    var body = Body(doc);
    var runs = body.Descendants<W.Text>().Select(t => t.Text).ToArray();
    return new Details(
        Hash(JsonSerializer.SerializeToUtf8Bytes(runs)), runs.Length, runs.Count(t => t == Marker),
        body.Descendants<W.Paragraph>().Count(), body.Descendants<W.Table>().Count(),
        body.Descendants<W.Drawing>().Count(), body.Descendants<W.SectionProperties>().Count(),
        body.Descendants<W.PageBreakBefore>().Count(),
        body.Descendants<W.Break>().Count(br => br.Type?.Value == W.BreakValues.Page),
        Validate(doc, FileFormatVersions.Office2007), Validate(doc, FileFormatVersions.Office2021));
}

static void Edit(MemoryStream bytes, bool reset)
{
    bytes.Position = 0;
    using var doc = WordprocessingDocument.Open(bytes, true);
    var body = Body(doc);
    if (reset)
    {
        body.Elements<W.Paragraph>().Single(p => p.InnerText == Marker).Remove();
    }
    else
    {
        var paragraph = new W.Paragraph(new W.Run(new W.Text(Marker)));
        var end = body.Elements<W.SectionProperties>().LastOrDefault();
        if (end is null) body.Append(paragraph);
        else body.InsertBefore(paragraph, end);
    }
    doc.MainDocumentPart!.Document!.Save();
}

static object Check(string file, out bool ok)
{
    if (new FileInfo(file).Length > MaxBytes || !file.EndsWith(".docx", StringComparison.OrdinalIgnoreCase))
        throw new InvalidDataException("Only generated DOCX files up to 8 MiB are supported.");
    using var original = File.Open(file, FileMode.Open, FileAccess.Read, FileShare.Read);
    string originalSha = Convert.ToHexString(SHA256.HashData(original));
    original.Position = 0;
    using var bytes = new MemoryStream();
    original.CopyTo(bytes);
    var before = Inspect(bytes);
    if (before.Markers != 0) throw new InvalidOperationException("Edit marker already present.");
    Edit(bytes, false);
    var edited = Inspect(bytes);
    Edit(bytes, true);
    var reset = Inspect(bytes);
    original.Position = 0;
    bool unchanged = originalSha == Convert.ToHexString(SHA256.HashData(original));
    bool editOK = edited.Markers == 1 && edited.TextNodes == before.TextNodes + 1
        && edited.Paragraphs == before.Paragraphs + 1;
    bool resetOK = JsonSerializer.Serialize(before) == JsonSerializer.Serialize(reset);
    ok = unchanged && editOK && resetOK && before.Office2007.Count == 0
        && before.Office2021.Count == 0 && edited.Office2007.Count == 0 && edited.Office2021.Count == 0;
    return new { file, originalSha, unchanged, before, edited, reset, editOK, resetOK, ok };
}

static Details NegativeControl()
{
    using var bytes = new MemoryStream();
    using (var doc = WordprocessingDocument.Create(bytes, WordprocessingDocumentType.Document))
    {
        // Deliberate schema violation. Text requires a run inside a paragraph.
        doc.AddMainDocumentPart().Document = new W.Document(new W.Body(new W.Text("INVALID")));
    }
    return Inspect(bytes);
}

var invalid = NegativeControl();
if (invalid.Office2007.Count == 0 || invalid.Office2021.Count == 0)
    throw new InvalidOperationException("Invalid package unexpectedly passed validation.");
var rows = new List<object>();
int failures = 0;
foreach (var file in args)
{
    try
    {
        rows.Add(Check(file, out bool ok));
        if (!ok) failures++;
    }
    catch (Exception ex)
    {
        rows.Add(new { file, failure = ex.GetType().Name, message = ex.Message });
        failures++;
    }
}
var report = new {
    sdk = typeof(WordprocessingDocument).Assembly.FullName,
    runtime = Environment.Version.ToString(), invalid, files = args.Length, failures, rows
};
Console.OutputEncoding = new UTF8Encoding(false);
Console.WriteLine(JsonSerializer.Serialize(report, new JsonSerializerOptions { WriteIndented = true }));
return failures == 0 ? 0 : 1;

record Finding(string? Id, string Category, string? Part, string? Path, string? Description);
record Schema(string Target, int Count, bool AtLimit, Dictionary<string, int> ById, Finding[] Examples);
record Details(string TextSha256, int TextNodes, int Markers, int Paragraphs, int Tables,
    int Drawings, int Sections, int BreakBefore, int ExplicitBreaks, Schema Office2007, Schema Office2021);
