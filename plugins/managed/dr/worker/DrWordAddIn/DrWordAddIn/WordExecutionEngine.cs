using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Word = Microsoft.Office.Interop.Word;

namespace DrWordAddIn
{
    public sealed class WordExecutionEngine
    {
        public ArtifactResult ApplyBatch(string sourcePath, EditBatch batch, LocalArtifactStore store)
        {
            var validationErrors = EditBatchValidator.Validate(batch);
            if (validationErrors.Count > 0) throw new InvalidOperationException(string.Join("; ", validationErrors));
            var workingCopy = store.CreateWorkingCopy(sourcePath, batch.CandidateId);
            var result = new ArtifactResult();
            Word.Application? application = null;
            Word.Document? document = null;
            try
            {
                application = CreateWordApplication();
                document = application.Documents.Open(workingCopy, ReadOnly: false, AddToRecentFiles: false);
                result.ExistingRevisionCount = document.Revisions.Count;
                result.CommentCount = document.Comments.Count;
                document.TrackRevisions = true;
                foreach (var operation in batch.Operations)
                {
                    try
                    {
                        ApplyOperation(application, document, operation);
                    }
                    catch (Exception exception)
                    {
                        result.Failures.Add($"{operation.IdempotencyKey}: {exception.Message}");
                    }
                }
                foreach (Word.TableOfContents tableOfContents in document.TablesOfContents) tableOfContents.Update();
                document.Fields.Update();
                document.Save();
                document.Close(Word.WdSaveOptions.wdSaveChanges);
                document = null;

                document = application.Documents.Open(workingCopy, ReadOnly: false, AddToRecentFiles: false);
                result.RevisionCount = document.Revisions.Count;
                if (document.Comments.Count != result.CommentCount)
                    result.Failures.Add("Existing Word comments were not preserved");
                if (result.RevisionCount < result.ExistingRevisionCount)
                    result.Failures.Add("Existing Word revisions were lost");
                if (batch.Operations.Count > 0 && result.Failures.Count == 0 && result.RevisionCount == result.ExistingRevisionCount)
                    result.Failures.Add("No native Word revisions were recorded for the requested edits");
                document.Close(Word.WdSaveOptions.wdSaveChanges);
                document = null;
            }
            finally
            {
                if (document != null) document.Close(Word.WdSaveOptions.wdDoNotSaveChanges);
                if (application != null) application.Quit(Word.WdSaveOptions.wdDoNotSaveChanges);
                if (document != null) Marshal.FinalReleaseComObject(document);
                if (application != null) Marshal.FinalReleaseComObject(application);
            }

            var committedPath = store.CommitContentAddressedArtifact(workingCopy);
            result.Path = committedPath;
            result.Sha256 = LocalArtifactStore.ComputeSha256(committedPath);
            store.WriteManifest(committedPath, new
            {
                run_id = batch.RunId,
                candidate_id = batch.CandidateId,
                original_sha256 = LocalArtifactStore.ComputeSha256(sourcePath),
                artifact_sha256 = result.Sha256,
                existing_revision_count = result.ExistingRevisionCount,
                revision_count = result.RevisionCount,
                comment_count = result.CommentCount,
                failures = result.Failures,
                operations = batch.Operations,
                verified_at = DateTime.UtcNow,
            });
            return result;
        }

        public string ExportFinal(string artifactPath, string destinationDirectory, bool cleanCopy, bool approved)
        {
            if (!approved) throw new InvalidOperationException("Final export requires deal-team approval");
            if (!File.Exists(artifactPath)) throw new FileNotFoundException("Artifact not found", artifactPath);
            Directory.CreateDirectory(destinationDirectory);
            var sourceName = Path.GetFileNameWithoutExtension(artifactPath);
            if (sourceName.EndsWith("_更新中", StringComparison.Ordinal)) sourceName = sourceName.Substring(0, sourceName.Length - "_更新中".Length);
            var destination = Path.Combine(destinationDirectory, sourceName + (cleanCopy ? "_清洁版" : "_修订版") + ".docx");
            File.Copy(artifactPath, destination, true);
            if (!cleanCopy) return destination;

            Word.Application? application = null;
            Word.Document? document = null;
            try
            {
                application = CreateWordApplication();
                document = application.Documents.Open(destination, ReadOnly: false, AddToRecentFiles: false);
                document.Revisions.AcceptAll();
                document.Save();
                document.Close(Word.WdSaveOptions.wdSaveChanges);
                document = null;
                return destination;
            }
            finally
            {
                if (document != null) document.Close(Word.WdSaveOptions.wdDoNotSaveChanges);
                if (application != null) application.Quit(Word.WdSaveOptions.wdDoNotSaveChanges);
                if (document != null) Marshal.FinalReleaseComObject(document);
                if (application != null) Marshal.FinalReleaseComObject(application);
            }
        }

        private static Word.Application CreateWordApplication()
        {
            return new Word.Application
            {
                Visible = false,
                DisplayAlerts = Word.WdAlertsLevel.wdAlertsNone,
            };
        }

        private static void ApplyOperation(Word.Application application, Word.Document document, EditOperation operation)
        {
            var newText = TokenText(operation.NewValue);
            switch (operation.Operation)
            {
                case "replace":
                    var oldText = TokenText(operation.OldValue);
                    var replaced = FindRange(document, string.IsNullOrEmpty(oldText) ? operation.Target : oldText);
                    replaced.Text = newText;
                    return;
                case "delete":
                    var deleted = FindRange(document, string.IsNullOrEmpty(TokenText(operation.OldValue)) ? operation.Target : TokenText(operation.OldValue));
                    deleted.Delete();
                    return;
                case "insert":
                    var insertion = InsertionRange(document, operation.Target);
                    insertion.InsertAfter(newText);
                    return;
                case "table_update_cell":
                    UpdateTableCell(document, operation.Target, newText);
                    return;
                case "table_insert_column":
                    InsertTableColumn(application, document, operation);
                    return;
                default:
                    throw new InvalidOperationException($"Unsupported operation: {operation.Operation}");
            }
        }

        private static Word.Range FindRange(Word.Document document, string text)
        {
            if (string.IsNullOrWhiteSpace(text)) throw new InvalidOperationException("Find text is empty");
            if (text.StartsWith("bookmark:", StringComparison.Ordinal))
            {
                var name = text.Substring("bookmark:".Length);
                if (!document.Bookmarks.Exists(name)) throw new InvalidOperationException($"Bookmark not found: {name}");
                return document.Bookmarks[name].Range;
            }
            var range = document.Content;
            var find = range.Find;
            find.ClearFormatting();
            find.Text = text;
            find.Forward = true;
            find.Wrap = Word.WdFindWrap.wdFindStop;
            find.MatchCase = false;
            find.MatchWholeWord = false;
            if (!find.Execute()) throw new InvalidOperationException($"Target text not found: {Abbreviate(text)}");
            return range;
        }

        private static Word.Range InsertionRange(Word.Document document, string target)
        {
            if (target.StartsWith("bookmark:", StringComparison.Ordinal)) return FindRange(document, target);
            if (target == "document:end") return document.Content;
            return FindRange(document, target);
        }

        private static void UpdateTableCell(Word.Document document, string target, string newText)
        {
            var parts = ParseTableTarget(target, "cell", 5);
            var table = document.Tables[parts[0]];
            if (parts[1] > table.Rows.Count || parts[2] > table.Columns.Count) throw new InvalidOperationException($"Table cell is outside the table: {target}");
            var range = table.Cell(parts[1], parts[2]).Range;
            range.End -= 1;
            range.Text = newText;
        }

        private static void InsertTableColumn(Word.Application application, Word.Document document, EditOperation operation)
        {
            var parts = ParseTableTarget(operation.Target, "column", 4);
            var table = document.Tables[parts[0]];
            var columnIndex = parts[1];
            if (columnIndex > table.Columns.Count + 1) throw new InvalidOperationException($"Table column is outside the table: {operation.Target}");
            if (columnIndex <= table.Columns.Count)
            {
                table.Columns[columnIndex].Select();
                application.Selection.InsertColumns();
            }
            else
            {
                table.Columns.Add();
            }
            var values = operation.NewValue?.ToObject<List<string>>() ?? new List<string>();
            for (var row = 1; row <= table.Rows.Count && row <= values.Count; row++)
            {
                if (string.IsNullOrWhiteSpace(values[row - 1])) continue;
                var range = table.Cell(row, columnIndex).Range;
                range.End -= 1;
                range.Text = values[row - 1];
            }
        }

        private static int[] ParseTableTarget(string target, string kind, int expectedParts)
        {
            var parts = target.Split(':');
            if (parts.Length != expectedParts || parts[0] != "table" || parts[expectedParts - 2] != kind)
                throw new InvalidOperationException($"Invalid table target: {target}");
            var values = new List<int>();
            for (var index = 1; index < parts.Length; index += 2)
            {
                if (!int.TryParse(parts[index], out var value) || value < 1) throw new InvalidOperationException($"Invalid table index: {target}");
                values.Add(value);
            }
            return values.ToArray();
        }

        private static string TokenText(JToken? token)
        {
            if (token == null || token.Type == JTokenType.Null) return "";
            return token.Type == JTokenType.String ? token.Value<string>() ?? "" : token.ToString(Formatting.None);
        }

        private static string Abbreviate(string text)
        {
            return text.Length <= 100 ? text : text.Substring(0, 100) + "…";
        }
    }
}
